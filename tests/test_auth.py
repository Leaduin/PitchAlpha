"""Cuentas con Google (Supabase): cada usuario ve solo lo suyo."""
import pytest

from tests.conftest import make_token

BET = {"match": "Junior vs Cali", "market": "Empate", "odds": 3.2, "stake": 10000, "market_code": "X"}


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.mark.usefixtures("with_auth")
class TestCuentas:
    def test_status_expone_solo_lo_publico(self, client):
        s = client.get("/api/status").json()
        assert s["auth_enabled"] is True and s["supabase_url"] == "https://prueba.supabase.co"
        assert s["supabase_anon_key"] == "anon-prueba"
        assert "jwt" not in str(s).lower() and "secreto" not in str(s)

    def test_token_invalido(self, client):
        assert client.get("/api/me", headers=H("abc.def.ghi")).status_code == 401
        assert client.get("/api/me", headers=H(make_token(secret="otro-secreto-cualquiera-largo-123456"))).status_code == 401
        assert client.get("/api/me", headers={"Authorization": "Basic abc"}).status_code == 401

    def test_token_vencido(self, client):
        r = client.get("/api/me", headers=H(make_token(exp=1)))
        assert r.status_code == 401 and "venció" in r.json()["detail"]

    def test_me_y_ajustes(self, client):
        m = client.get("/api/me", headers=H(make_token())).json()
        assert m["user"]["id"] == "user-1" and m["user"]["name"] == "Ana"
        r = client.put("/api/me/settings", json={"bankroll": 250000}, headers=H(make_token()))
        assert r.status_code == 200 and r.json()["settings"]["bankroll"] == 250000
        assert client.get("/api/me", headers=H(make_token())).json()["settings"]["bankroll"] == 250000
        assert client.put("/api/me/settings", json={"bankroll": 1}).status_code == 401

    def test_anonimo_no_guarda_en_servidor_publico(self, client):
        assert client.post("/api/bets", json=BET).status_code == 401
        d = client.get("/api/bets").json()
        assert d["bets"] == [] and d.get("login_required") is True

    def test_cada_usuario_ve_solo_lo_suyo(self, client):
        a, b = make_token("user-a"), make_token("user-b", "b@gmail.com")
        ida = client.post("/api/bets", json=BET, headers=H(a)).json()["id"]
        client.post("/api/bets", json={**BET, "stake": 5000}, headers=H(b))
        la = client.get("/api/bets", headers=H(a)).json()["bets"]
        lb = client.get("/api/bets", headers=H(b)).json()["bets"]
        assert len(la) == 1 and len(lb) == 1 and la[0]["stake"] == 10000 and lb[0]["stake"] == 5000
        # B no puede liquidar ni borrar lo de A
        assert client.post(f"/api/bets/{ida}/settle", json={"status": "ganada"}, headers=H(b)).status_code == 400
        client.delete(f"/api/bets/{ida}", headers=H(b))
        assert len(client.get("/api/bets", headers=H(a)).json()["bets"]) == 1
        # resultados tambien por usuario
        assert client.get("/api/results", headers=H(a)).json()["predicciones"] == []

    def test_borrar_mis_datos(self, client):
        a = make_token("user-a")
        client.post("/api/bets", json=BET, headers=H(a))
        assert client.delete("/api/me", headers=H(a)).status_code == 200
        assert client.get("/api/bets", headers=H(a)).json()["bets"] == []

    def test_cron_refresh(self, client, monkeypatch):
        from app import config
        monkeypatch.setattr(config, "CRON_TOKEN", "tok-cron")
        assert client.post("/api/results/refresh").status_code == 401
        assert client.post("/api/results/refresh", headers={"X-Cron-Token": "malo"}).status_code == 401
        r = client.post("/api/results/refresh", headers={"X-Cron-Token": "tok-cron"})
        assert r.status_code == 200 and r.json()["settled"] == 0
