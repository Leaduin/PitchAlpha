"""Revisión "¿por qué?" y partidos que no se jugaron, sin red."""
import pytest

from app import db, review


def _pred(hg, ag, probs, odds=None, verdict=None, vodds=None):
    pid = db.save_prediction("es:col.1", "Nacional", "Once", "Atlético Nacional", "Once Caldas",
                             "2026-11-14T20:00Z", probs, probs, odds or {}, verdict, vodds)
    db.finish_prediction(pid, hg, ag)
    return pid


def _stats(on_h, on_a, tot_h=12, tot_a=8, red=None):
    st = [{"key": "possessionPct", "label": "Posesión %", "home": "60", "away": "40"},
          {"key": "totalShots", "label": "Tiros", "home": str(tot_h), "away": str(tot_a)},
          {"key": "shotsOnTarget", "label": "Tiros al arco", "home": str(on_h), "away": str(on_a)},
          {"key": "redCards", "label": "Rojas", "home": "0", "away": "0"}]
    ev = [{"min": "88'", "kind": "gol", "side": "away", "player": "X"}]
    if red:
        ev.insert(0, {"min": red[1], "kind": "roja", "side": red[0], "player": "Defensa"})
    return {"stats": st, "events": ev}


@pytest.fixture
def fake_espn(monkeypatch):
    from app.data import espn
    state = {}
    monkeypatch.setattr(review, "_find_event", lambda p: {"id": "1"})
    monkeypatch.setattr(review, "_form_before", lambda p: {})
    monkeypatch.setattr(espn, "summary", lambda slug, ev: state["sum"])
    return state


P = {"1": 0.56, "X": 0.24, "2": 0.20}


def test_acierto_con_dominio(fake_espn):
    fake_espn["sum"] = _stats(8, 2)
    r = review.get(_pred(2, 0, P))
    assert r["hit"] and r["tone"] == "ok" and "8 tiros al arco contra 2" in r["reasons"][0]


def test_fallo_con_mala_suerte(fake_espn):
    fake_espn["sum"] = _stats(8, 2)
    r = review.get(_pred(1, 1, P, odds={"1": 2.1, "X": 3.2, "2": 3.6}, verdict="1", vodds=2.1))
    assert not r["hit"] and r["tone"] == "unlucky" and "no las convirtió" in r["reasons"][0]
    assert r["bet"]["won"] is False and "56 de cada 100" in r["bet"]["why"]
    assert any("BetPlay el favorito era Atlético Nacional" in b for b in r["before"])


def test_fallo_rival_mejor(fake_espn):
    fake_espn["sum"] = _stats(1, 7, 6, 15)
    r = review.get(_pred(0, 1, P))
    assert r["tone"] == "miss" and "Once Caldas" in r["title"]
    assert "Pasó lo poco probable" in r["lesson"]  # le dábamos 20 de cada 100


def test_expulsion_temprana(fake_espn):
    fake_espn["sum"] = _stats(3, 4, red=("home", "25'"))
    r = review.get(_pred(0, 1, P))
    assert r["tone"] == "unlucky" and "expulsión" in r["title"].lower()


def test_pendiente_no_tiene_revision(fake_espn):
    pid = db.save_prediction("es:col.1", "A", "B", "A", "B", None, P, P, {}, None, None)
    with pytest.raises(ValueError):
        review.get(pid)
    with pytest.raises(KeyError):
        review.get(9999)


def test_partido_aplazado_queda_anulado():
    pid = db.save_prediction("es:col.1", "A", "B", "A", "B", None, P, P, {}, "1", 2.0)
    bid = db.add_bet("A vs B", "Gana A", 2.0, 10000, 0.6, 0.2, "1", pid)
    db.void_prediction(pid)
    assert next(p for p in db.list_predictions() if p["id"] == pid)["status"] == "anulado"
    assert next(b for b in db.list_bets() if b["id"] == bid)["status"] == "nula"
    assert db.count_pending() == 0


def test_endpoint_review(client, fake_espn):
    fake_espn["sum"] = _stats(8, 2)
    pid = _pred(2, 0, P)
    r = client.get(f"/api/predictions/{pid}/review")
    assert r.status_code == 200 and r.json()["hit"] is True
    assert client.get("/api/predictions/9999/review").status_code == 404
