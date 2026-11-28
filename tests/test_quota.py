"""Cupo diario de IA y clave propia cifrada, sin red."""
import pytest
from fastapi import HTTPException

from app import config, db, quota
from app.auth import User
from tests.conftest import make_token


@pytest.fixture
def secret(monkeypatch):
    monkeypatch.setenv("APP_SECRET", "secreto-de-prueba-largo-123456")
    monkeypatch.setenv("OWNER_EMAILS", "dueno@gmail.com")
    monkeypatch.setattr(quota, "validate_key", lambda k: k.startswith("gsk_bueno"))
    monkeypatch.setitem(quota.LIMITS, "explain", 2)


def test_modo_local_sin_limite():
    assert quota.key_for(None, "explain") is None


def test_sin_cuenta_con_cuentas_activas_pide_login(with_auth):
    with pytest.raises(HTTPException) as e:
        quota.key_for(None, "explain")
    assert e.value.status_code == 401


def test_cupo_diario(with_auth, secret):
    u = User(id="u1", email="ana@gmail.com")
    assert quota.key_for(u, "explain") is None and quota.key_for(u, "explain") is None
    with pytest.raises(HTTPException) as e:
        quota.key_for(u, "explain")
    assert e.value.status_code == 429 and e.value.detail["code"] == "quota"
    assert quota.status(u)["used"]["explain"] == 2
    # otro tipo de uso tiene su propio cupo
    assert quota.key_for(u, "vision") is None


def test_dueno_sin_cupo(with_auth, secret):
    u = User(id="u2", email="Dueno@Gmail.com")
    for _ in range(5):
        assert quota.key_for(u, "explain") is None
    assert quota.status(u)["unlimited"] is True


def test_clave_propia_cifrada(with_auth, secret):
    u = User(id="u3", email="ana@gmail.com")
    with pytest.raises(HTTPException):
        quota.save_key(u, "gsk_malo_xxxxxxxxxxxxxxxxxxxx")
    st = quota.save_key(u, "gsk_bueno_1234567890abcdefXYZ9")
    assert st["own_key"] and st["key_hint"] == "gsk_…XYZ9"
    raw = db.get_user_settings("u3")["llm_key_enc"]
    assert "gsk_bueno" not in raw  # guardada cifrada
    for _ in range(5):  # sin límite con su clave
        assert quota.key_for(u, "explain") == "gsk_bueno_1234567890abcdefXYZ9"
    assert not quota.delete_key(u)["own_key"]


def test_me_no_filtra_la_clave(client, with_auth, secret):
    h = {"Authorization": "Bearer " + make_token(sub="u4")}
    r = client.put("/api/me/llm-key", json={"key": "gsk_bueno_1234567890abcdefXYZ9"}, headers=h)
    assert r.status_code == 200 and "gsk_bueno" not in r.text
    me = client.get("/api/me", headers=h)
    assert me.status_code == 200 and "gsk_bueno" not in me.text and "llm_key_enc" not in me.text
    assert me.json()["ai"]["own_key"] is True
    assert client.delete("/api/me/llm-key", headers=h).json()["own_key"] is False


def test_sin_app_secret_no_acepta_claves(with_auth, monkeypatch):
    monkeypatch.setenv("APP_SECRET", "")
    with pytest.raises(HTTPException) as e:
        quota.save_key(User(id="u5"), "gsk_bueno_1234567890abcdefXYZ9")
    assert e.value.status_code == 503
    assert config.auth_enabled()
