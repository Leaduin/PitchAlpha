"""Humo de la API en modo local (sin cuentas, sin red)."""
from tests.conftest import make_token

BET = {"match": "Nacional vs Millonarios", "market": "Gana Nacional", "odds": 2.1, "stake": 15000,
       "model_prob": 0.55, "edge": 0.155, "market_code": "1"}


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["db"] == "sqlite"


def test_status_sin_claves(client):
    s = client.get("/api/status").json()
    assert s["llm"] is False and s["api_football"] is False
    assert s["auth_enabled"] is False and s["supabase_url"] is None


def test_pwa_files(client):
    assert client.get("/manifest.webmanifest").status_code == 200
    assert client.get("/privacidad").status_code == 200
    r = client.get("/sw.js")
    assert r.status_code == 200 and r.headers["service-worker-allowed"] == "/"


def test_leagues(client):
    ls = client.get("/api/leagues").json()
    assert any(l["key"] == "es:col.1" for l in ls)


def test_me_modo_local(client):
    m = client.get("/api/me").json()
    assert m["user"] is None and m["auth_enabled"] is False and m["settings"]["bankroll"] > 0


def test_bets_ciclo_completo(client):
    r = client.post("/api/bets", json=BET)
    assert r.status_code == 200
    bid = r.json()["id"]
    data = client.get("/api/bets").json()
    assert data["stats"]["pending"] == 1 and data["bets"][0]["id"] == bid
    assert client.post(f"/api/bets/{bid}/settle", json={"status": "ganada"}).status_code == 200
    st = client.get("/api/bets").json()["stats"]
    assert st["won"] == 1 and st["profit"] == round(15000 * 1.1)
    assert st["month_profit"] == st["profit"]
    assert client.post(f"/api/bets/{bid}/settle", json={"status": "loquesea"}).status_code == 400
    assert client.delete(f"/api/bets/{bid}").status_code == 200
    assert client.get("/api/bets").json()["stats"]["total"] == 0


def test_bets_validacion(client):
    assert client.post("/api/bets", json={**BET, "odds": 0.5}).status_code == 422
    assert client.post("/api/bets", json={**BET, "stake": -1}).status_code == 422


def test_analyze_mismo_equipo(client):
    r = client.post("/api/analyze", json={"league": "es:col.1", "home": "A", "away": "A"})
    assert r.status_code == 400 and "distintos" in r.json()["detail"]


def test_results_vacio(client):
    r = client.get("/api/results").json()
    assert r["terminados"] == 0 and r["pendientes"] == 0 and r["predicciones"] == []


def test_token_sin_cuentas_configuradas(client):
    r = client.get("/api/me", headers={"Authorization": f"Bearer {make_token()}"})
    assert r.status_code == 401


def test_vista_previa_no_guarda(client, monkeypatch):
    """Al elegir un partido se muestra lo más probable sin guardar el pronóstico."""
    from app import service
    seen = {}

    def fake(*a, **kw):
        seen["save"] = kw.get("save")
        return {"ok": True}
    monkeypatch.setattr(service, "analyze", fake)
    body = {"league": "es:col.1", "home": "A", "away": "B"}
    assert client.post("/api/analyze", json={**body, "preview": True}).status_code == 200
    assert seen["save"] is False
    client.post("/api/analyze", json=body)
    assert seen["save"] is True
