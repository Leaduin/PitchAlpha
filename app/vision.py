"""Lee pantallazos de BetPlay (cupones de "Mis apuestas" o listas de cuotas) con un
modelo de vision gratuito (Groq por defecto). Solo interpreta la imagen que la persona
envia: nunca se conecta a BetPlay.
"""
from __future__ import annotations

import base64
import json

import requests

from app import config, llm

# Modelos con vision por proveedor, en orden de preferencia
VISION_PREFERRED = {
    "groq": ["qwen/qwen3.8-27b", "meta-llama/llama-4-scout-17b-16e-instruct",
             "meta-llama/llama-4-maverick-17b-128e-instruct"],
    "gemini": ["gemini-2.5-flash", "gemini-2.0-flash"],
    "openrouter": ["qwen/qwen2.5-vl-72b-instruct:free", "meta-llama/llama-4-scout:free"],
}
_resolved: str | None = None

MARKETS = "1 (gana local), X (empate), 2 (gana visitante), 1X, X2, 12, OVER_2.5, UNDER_2.5, OVER_1.5, UNDER_1.5, OVER_3.5, UNDER_3.5, BTTS_SI (ambos marcan), BTTS_NO"

PROMPT = f"""Lee este pantallazo de la casa de apuestas BetPlay (Colombia) y responde SOLO con JSON valido.
Si es un cupon o la seccion "Mis apuestas", responde:
{{"tipo": "cupon", "cupones": [{{
  "id": "ID del cupon o null",
  "fecha": "fecha y hora tal como aparece o null",
  "clase": "Sencilla | Doble | Triple | Combinada | Otra",
  "estado": "pendiente | ganada | perdida | cobrada | nula",
  "cuota_total": numero o null,
  "apuesta": numero en pesos (400000, sin puntos ni signos) o null,
  "pago": numero en pesos o null,
  "selecciones": [{{"local": "equipo local", "visitante": "equipo visitante",
                    "seleccion": "texto de la seleccion (ej. Resultado Final: Bayer Leverkusen)",
                    "mercado": "uno de: {MARKETS}, o null si no aplica",
                    "cuota": numero o null, "competicion": "texto o null",
                    "estado": "pendiente | ganada | perdida | en_vivo | null"}}]
}}]}}
"Cobro de apuesta confirmado" o "Cobro anticipado" = estado "cobrada" (usa el pago mostrado).
Para "mercado": "Resultado Final: <equipo>" es 1 si ese equipo es el local y 2 si es el visitante; "Empate" es X.
Si es una lista de partidos con cuotas, responde:
{{"tipo": "cuotas", "partidos": [{{"local": "...", "visitante": "...", "hora": "texto o null",
  "cuotas": {{"1": numero, "X": numero, "2": numero}}}}]}}
Copia los nombres de los equipos tal como aparecen. Ojo con los separadores: "$1,018,981" y "$ 1.018.981" son 1018981; las cuotas usan punto decimal (3.12).
Si no es nada de eso: {{"tipo": "otro"}}"""


def enabled() -> bool:
    return llm.enabled()


def _model() -> str:
    global _resolved
    import os
    if os.getenv("LLM_VISION_MODEL"):
        return os.environ["LLM_VISION_MODEL"]
    if _resolved:
        return _resolved
    prefs = VISION_PREFERRED.get(config.LLM_PROVIDER, [])
    try:
        r = requests.get(f"{llm.PROVIDERS[config.LLM_PROVIDER]}/models", headers=llm._headers(), timeout=15)
        ids = {m["id"].removeprefix("models/") for m in r.json().get("data", [])}
        _resolved = next((m for m in prefs if m in ids), None) or next(
            (i for i in sorted(ids) if any(w in i for w in ("scout", "maverick", "vision", "-vl"))), prefs[0])
    except Exception:  # noqa: BLE001
        _resolved = prefs[0]
    return _resolved


def read_screenshot(image: bytes, mime: str = "image/jpeg", api_key: str | None = None) -> dict:
    """Devuelve el JSON interpretado o {"error": ...}. api_key: clave propia (None = servidor)."""
    if not enabled() and not api_key:
        return {"error": "Falta configurar LLM_API_KEY en el archivo .env"}
    url = f"data:{mime};base64,{base64.b64encode(image).decode()}"
    body = {
        "model": _model(), "temperature": 0, "max_tokens": 2500,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": PROMPT},
            {"type": "image_url", "image_url": {"url": url}}]}],
    }
    try:
        import time
        for wait in (0, 8, 20):  # el plan gratis limita peticiones por minuto
            time.sleep(wait)
            r = requests.post(f"{llm.PROVIDERS[config.LLM_PROVIDER]}/chat/completions",
                              json=body, headers=llm._headers(api_key), timeout=90)
            if r.status_code != 429:
                break
        if r.status_code == 429:
            return {"error": "El lector de imágenes está ocupado (límite del plan gratis). Intenta en un minuto."}
        if r.status_code != 200:
            return {"error": f"El lector de imágenes respondió {r.status_code}: {r.text[:200]}"}
        return llm._parse(r.json()["choices"][0]["message"]["content"] or "")
    except (requests.RequestException, KeyError, json.JSONDecodeError) as e:
        return {"error": f"No se pudo leer la imagen: {e}"}


def num(x) -> float | None:
    """'$1,018,981' / '1.018.981' / '3.12' / 400000 -> float."""
    if x is None or x == "":
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = "".join(ch for ch in str(x) if ch.isdigit() or ch in ".,")
    if not s:
        return None
    if "," in s and "." in s:  # el ultimo separador es el decimal
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        s = s.replace("." if dec == "," else ",", "").replace(",", ".")
    elif s.count(",") + s.count(".") >= 2 or (len(s.split(",")[-1]) == 3 and "," in s) \
            or (len(s.split(".")[-1]) == 3 and "." in s):
        s = s.replace(",", "").replace(".", "")  # separadores de miles
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None
