"""Pruebas sin red ni claves: base de datos temporal, sin hilo de resultados, sin cuentas."""
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_tmp = Path(os.environ.get("PYTEST_TMP", ROOT / ".pytest_tmp"))
_tmp.mkdir(exist_ok=True)
os.environ["DB_PATH"] = str(_tmp / "test.db")
os.environ["DISABLE_BACKGROUND"] = "1"
os.environ["PREWARM"] = "0"
for k in ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_JWT_SECRET", "DATABASE_URL",
          "LLM_API_KEY", "API_FOOTBALL_KEY", "ODDS_API_KEY", "ALLOWED_ORIGINS", "CRON_TOKEN",
          "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_WEBHOOK_URL", "RENDER_EXTERNAL_URL", "SPACE_HOST"):
    os.environ[k] = ""

from fastapi.testclient import TestClient  # noqa: E402

from app import config, db  # noqa: E402
from app.main import app  # noqa: E402

TEST_SECRET = "secreto-de-prueba-con-mas-de-32-caracteres-123456"


@pytest.fixture(autouse=True)
def fresh_db():
    p = Path(os.environ["DB_PATH"])
    if p.exists():
        p.unlink()
    db.reset_for_tests()
    yield
    db.reset_for_tests()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def with_auth(monkeypatch):
    """Activa cuentas con un secreto HS256 de prueba (sin tocar Supabase)."""
    monkeypatch.setattr(config, "SUPABASE_URL", "https://prueba.supabase.co")
    monkeypatch.setattr(config, "SUPABASE_ANON_KEY", "anon-prueba")
    monkeypatch.setattr(config, "SUPABASE_JWT_SECRET", TEST_SECRET)
    yield


def make_token(sub: str = "user-1", email: str = "ana@gmail.com", secret: str = TEST_SECRET, **extra) -> str:
    import time

    import jwt
    claims = {"sub": sub, "email": email, "aud": "authenticated", "role": "authenticated",
              "exp": int(time.time()) + 3600, "user_metadata": {"full_name": "Ana", "avatar_url": "https://x/y.png"}}
    claims.update(extra)
    return jwt.encode(claims, secret, algorithm="HS256")
