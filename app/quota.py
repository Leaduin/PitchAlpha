"""Uso de la IA por persona: cupo diario con la clave del dueño o la clave propia (cifrada).

- Modo local (sin cuentas): la clave del servidor, sin límite.
- Con cuentas: cada persona tiene un cupo diario con la clave del servidor. Si pega su propia
  clave gratis de Groq, usa la suya sin límite de la app. Los correos de OWNER_EMAILS no tienen cupo.
- La clave propia se guarda cifrada (Fernet con APP_SECRET) y nunca se devuelve al navegador.
"""
from __future__ import annotations

import base64
import hashlib
import os
from datetime import datetime, timedelta, timezone

import requests
from fastapi import HTTPException

from app import config, db, llm

LIMITS = {"explain": int(os.getenv("AI_DAILY_EXPLAIN", "5")), "vision": int(os.getenv("AI_DAILY_VISION", "10"))}
LABELS = {"explain": "explicaciones con IA", "vision": "lecturas de pantallazos"}
COL = timezone(timedelta(hours=-5))


def owners() -> set[str]:
    return {e.strip().lower() for e in os.getenv("OWNER_EMAILS", "").split(",") if e.strip()}


def is_owner(user) -> bool:
    return bool(user and user.email and user.email.lower() in owners())


def _secret() -> str:
    return os.getenv("APP_SECRET", "")


def own_keys_enabled() -> bool:
    return len(_secret()) >= 16


def _fernet():
    from cryptography.fernet import Fernet
    key = base64.urlsafe_b64encode(hashlib.sha256(f"cuota-justa-llm:{_secret()}".encode()).digest())
    return Fernet(key)


def _today() -> str:
    return datetime.now(COL).strftime("%Y-%m-%d")


def usage(user_id: str) -> dict:
    st = db.get_user_settings(user_id)
    used = st.get(f"ai_use:{_today()}") or {}
    return {k: int(used.get(k, 0)) for k in LIMITS}


def status(user) -> dict:
    """Lo que la persona ve de su IA (sin la clave)."""
    if user is None:
        return {"unlimited": not config.auth_enabled(), "own_key": False}
    st = db.get_user_settings(user.id)
    own = bool(st.get("llm_key_enc"))
    return {"unlimited": own or is_owner(user), "own_key": own, "key_hint": st.get("llm_key_hint"),
            "owner": is_owner(user), "limits": LIMITS, "used": usage(user.id),
            "own_keys_enabled": own_keys_enabled(), "provider": config.LLM_PROVIDER}


def key_for(user, kind: str) -> str | None:
    """Clave a usar para esta llamada. None = la del servidor. Lanza 401/429 si no se puede."""
    if user is None:
        if config.auth_enabled():
            raise HTTPException(401, "Entra con Google para usar la IA")
        return None  # modo local: tu propia app, sin límite
    st = db.get_user_settings(user.id)
    if st.get("llm_key_enc") and own_keys_enabled():
        try:
            return _fernet().decrypt(st["llm_key_enc"].encode()).decode()
        except Exception:  # noqa: BLE001 - APP_SECRET cambió: hay que volver a pegarla
            pass
    if is_owner(user):
        return None
    day = f"ai_use:{_today()}"
    used = st.get(day) or {}
    n = int(used.get(kind, 0))
    if n >= LIMITS[kind]:
        raise HTTPException(429, {"code": "quota", "kind": kind, "limit": LIMITS[kind],
                                  "message": f"Usaste tus {LIMITS[kind]} {LABELS[kind]} de hoy. "
                                             "Mañana se renueva, o crea tu clave gratis de Groq "
                                             "(2 minutos) para usarla sin límite."})
    used[kind] = n + 1
    db.set_user_settings(user.id, {day: used})
    return None


def validate_key(key: str) -> bool:
    """Prueba la clave con una llamada corta al proveedor (no gasta cupo de texto)."""
    try:
        r = requests.get(f"{llm.PROVIDERS[config.LLM_PROVIDER]}/models",
                         headers={"Authorization": f"Bearer {key}"}, timeout=15)
        return r.status_code == 200
    except requests.RequestException:
        return False


def save_key(user, key: str) -> dict:
    key = (key or "").strip()
    if not own_keys_enabled():
        raise HTTPException(503, "Este servidor todavía no permite claves propias (falta APP_SECRET)")
    if len(key) < 20 or len(key) > 200 or " " in key:
        raise HTTPException(400, "Esa no parece una clave válida. Cópiala completa desde console.groq.com/keys")
    if not validate_key(key):
        raise HTTPException(400, "La clave no funcionó. Revisa que la copiaste completa y que esté activa.")
    db.set_user_settings(user.id, {"llm_key_enc": _fernet().encrypt(key.encode()).decode(),
                                   "llm_key_hint": f"{key[:4]}…{key[-4:]}"})
    return status(user)


def delete_key(user) -> dict:
    with db.conn() as c:
        c.execute("DELETE FROM user_settings WHERE user_id=? AND key IN ('llm_key_enc','llm_key_hint')", (user.id,))
    return status(user)


PRIVATE_PREFIXES = ("llm_key", "ai_use:")


def public_settings(st: dict) -> dict:
    """Ajustes que sí pueden ir al navegador (nunca la clave cifrada ni los contadores)."""
    return {k: v for k, v in st.items() if not k.startswith(PRIVATE_PREFIXES)}
