"""Cuentas: solo "Entrar con Google" a traves de Supabase Auth.

El navegador, la extension y la app movil obtienen un token (JWT) de Supabase y lo
mandan en cada peticion como `Authorization: Bearer <token>`. Aqui solo se verifica
la firma y se saca el id del usuario. Sin token -> modo local (user_id = None).

Soporta las dos formas de firmar de Supabase:
  - HS256 con SUPABASE_JWT_SECRET (proyectos antiguos / "legacy JWT secret")
  - ES256/RS256 con las claves publicas del proyecto (JWKS), sin secreto alguno
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, Header, HTTPException

from app import config

_jwks_client: jwt.PyJWKClient | None = None


@dataclass
class User:
    id: str
    email: str | None = None
    name: str | None = None
    avatar: str | None = None

    def public(self) -> dict:
        return {"id": self.id, "email": self.email, "name": self.name, "avatar": self.avatar}


def _jwks() -> jwt.PyJWKClient:
    global _jwks_client
    if _jwks_client is None:
        _jwks_client = jwt.PyJWKClient(f"{config.SUPABASE_URL}/auth/v1/.well-known/jwks.json",
                                       cache_keys=True, lifespan=3600)
    return _jwks_client


def verify(token: str) -> User:
    """Devuelve el usuario del token o lanza HTTPException(401)."""
    if not config.auth_enabled():
        raise HTTPException(401, "Este servidor no tiene cuentas configuradas")
    try:
        header = jwt.get_unverified_header(token)
        alg = header.get("alg", "HS256")
        if alg == "HS256":
            if not config.SUPABASE_JWT_SECRET:
                raise HTTPException(401, "Falta SUPABASE_JWT_SECRET en el servidor")
            claims = jwt.decode(token, config.SUPABASE_JWT_SECRET, algorithms=["HS256"], audience="authenticated")
        else:
            key = _jwks().get_signing_key_from_jwt(token).key
            claims = jwt.decode(token, key, algorithms=[alg], audience="authenticated")
    except HTTPException:
        raise
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "Tu sesión venció. Vuelve a entrar con Google.")
    except Exception:  # noqa: BLE001 - token invalido, firma incorrecta, JWKS caido...
        raise HTTPException(401, "Sesión no válida. Vuelve a entrar con Google.")
    meta = claims.get("user_metadata") or {}
    return User(id=str(claims["sub"]), email=claims.get("email"),
                name=meta.get("full_name") or meta.get("name"),
                avatar=meta.get("avatar_url") or meta.get("picture"))


def current_user(authorization: Annotated[str | None, Header()] = None) -> User | None:
    """Dependencia FastAPI: usuario del token, o None en modo local (sin token)."""
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Encabezado Authorization inválido")
    return verify(token.strip())


def require_user(user: Annotated[User | None, Depends(current_user)]) -> User:
    if user is None:
        raise HTTPException(401, "Entra con Google para usar esta función")
    return user


CurrentUser = Annotated[User | None, Depends(current_user)]
RequiredUser = Annotated[User, Depends(require_user)]


def uid(user: User | None) -> str | None:
    return user.id if user else None
