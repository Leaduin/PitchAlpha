"""Lectura del partido en lenguaje simple. Usa proveedores gratuitos con API
compatible con OpenAI (Groq por defecto). Devuelve un objeto estructurado
para que la interfaz lo presente de forma ordenada.
"""
from __future__ import annotations

import json
import re

import requests

from app import config

PROVIDERS = {
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "openrouter": "https://openrouter.ai/api/v1",
}
# Preferencia si LLM_MODEL esta vacio o el modelo deja de existir
PREFERRED = {
    "groq": ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b", "llama-3.3-70b-versatile"],
    "gemini": ["gemini-2.5-flash", "gemini-2.0-flash"],
    "openrouter": ["openai/gpt-oss-120b:free", "meta-llama/llama-3.3-70b-instruct:free"],
}
_resolved_model: str | None = None

SYSTEM = """Eres un analista de futbol que explica apuestas a personas sin conocimientos tecnicos. Espanol de Colombia, tuteo, frases cortas y claras.
Reglas:
- Usa SOLO los datos entregados. No inventes lesiones, noticias, alineaciones ni estadisticas.
- Nada de jerga (no digas "edge", "Kelly", "Brier", "EV", "Poisson"). Habla de "de cada 10 veces", "BetPlay paga", "ventaja".
- El veredicto ya fue calculado; explicalo y respeta su decision. Si es no apostar, explica por que es lo sensato.
- Nunca prometas ganancias. No menciones que eres una IA ni un modelo de lenguaje.
- Expresa probabilidades como "X de cada 100" o porcentajes enteros, nunca decimales como 0.55.
- Nunca afirmes un resultado como si ya hubiera pasado ni anuncies un marcador exacto ("empatan 1-1", "gana Nacional"). Habla en probabilidades: "partido parejo con leve ventaja local", "Nacional llega como favorito".
- Si no hay informacion de bajas, la confianza no puede ser "alta".
- Si la alineacion esta confirmada y faltan titulares habituales, nombralos en "claves" y explica si debilitan al equipo (por ejemplo, el arquero o el goleador). Si no esta confirmada, pide en "revisar" mirarla una hora antes.
- Si el partido esta en vivo, dilo en el resumen con el marcador y el minuto, y advierte que el pronostico es de antes del partido.
- No confundas las fuentes: "estadisticas solas" y "estimacion final" son NUESTRAS cifras; lo de BetPlay es solo "lo que supone la cuota de BetPlay". Nunca atribuyas a BetPlay un numero nuestro.
Responde UNICAMENTE con JSON valido con estas claves:
{"titular": "una frase de maximo 12 palabras que resuma el partido",
 "resumen": "2 o 3 frases sobre como llegan los equipos y que se espera",
 "claves": ["3 datos concretos de los entregados que sostienen el veredicto"],
 "revisar": ["2 o 3 cosas que la persona debe confirmar antes de apostar (ej. alineaciones, bajas)"],
 "confianza": "baja | media | alta"}"""


def enabled() -> bool:
    return bool(config.LLM_API_KEY) and config.LLM_PROVIDER in PROVIDERS


def _headers(api_key: str | None = None):
    return {"Authorization": f"Bearer {api_key or config.LLM_API_KEY}"}


def _pick_model() -> str:
    global _resolved_model
    if config.LLM_MODEL:
        return config.LLM_MODEL
    if _resolved_model:
        return _resolved_model
    prefs = PREFERRED.get(config.LLM_PROVIDER, [])
    try:
        r = requests.get(f"{PROVIDERS[config.LLM_PROVIDER]}/models", headers=_headers(), timeout=15)
        ids = {m["id"].removeprefix("models/") for m in r.json().get("data", [])}
        _resolved_model = next((m for m in prefs if m in ids), prefs[0])
    except Exception:  # noqa: BLE001
        _resolved_model = prefs[0]
    return _resolved_model


def _parse(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return {"resumen": text.strip()}


def explain(context: dict, api_key: str | None = None) -> dict:
    """api_key: clave propia de la persona (None = la del servidor)."""
    if not enabled() and not api_key:
        return {"error": "Falta configurar LLM_API_KEY en el archivo .env"}
    model = _pick_model()
    body = {
        "model": model,
        "temperature": 0.4,
        "max_tokens": 2000,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": json.dumps(context, ensure_ascii=False, default=str)},
        ],
    }
    if "gpt-oss" in model:
        body["reasoning_effort"] = "low"
    try:
        r = requests.post(f"{PROVIDERS[config.LLM_PROVIDER]}/chat/completions",
                          json=body, headers=_headers(api_key), timeout=60)
        if r.status_code != 200:
            return {"error": f"El servicio de análisis respondió {r.status_code}: {r.text[:200]}"}
        out = _parse(r.json()["choices"][0]["message"]["content"] or "")
        out["modelo"] = model
        return out
    except requests.RequestException as e:
        return {"error": f"No se pudo conectar con el servicio de análisis: {e}"}
