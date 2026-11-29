"""Referencia Pinnacle: probabilidad justa, emparejar nombres y decidir solo con ventaja real."""
from app import service
from app.data import sharp

EVENTS = [{
    "home_team": "Manchester United", "away_team": "Tottenham Hotspur", "commence_time": "2026-11-30T16:30:00Z",
    "bookmakers": [{"key": "pinnacle", "last_update": "2026-11-29T10:00:00Z", "markets": [{"key": "h2h", "outcomes": [
        {"name": "Manchester United", "price": 2.10}, {"name": "Tottenham Hotspur", "price": 3.60},
        {"name": "Draw", "price": 3.70}]}]}],
}, {"home_team": "Sin Pinnacle", "away_team": "Otro", "bookmakers": []}]


def _evals(odds):
    return [{"market": k, "odds": o, "edge": 0.0, "p_final": 0.3, "p_model": 0.3, "value": False, "stake": 0.0, "fair_odds": 3.3}
            for k, o in odds.items()]


def test_fair_quita_margen():
    f = sharp.fair({"1": 2.10, "X": 3.70, "2": 3.60})
    assert abs(sum(f.values()) - 1) < 0.001
    assert f["1"] > f["2"] and f["1"] < 1 / 2.10  # sin margen, por debajo de lo implícito


def test_parse_y_emparejar_nombres(monkeypatch):
    parsed = sharp._parse(EVENTS)
    assert len(parsed) == 1 and set(parsed[0]["odds"]) == {"1", "X", "2"}
    monkeypatch.setattr(sharp, "league_odds", lambda lg: parsed)
    m = sharp.for_match("fd:E0", ["Man United", "Manchester United"], ["Tottenham", "Tottenham Hotspur"])
    assert m and m["odds"]["X"] == 3.70
    assert sharp.for_match("fd:E0", ["Arsenal"], ["Chelsea"]) is None


def test_con_pinnacle_solo_apuesta_si_betplay_paga_de_mas():
    ref = sharp._parse(EVENTS)[0]
    p1 = ref["fair"]["1"]
    evals = _evals({"1": round(1 / p1 * 1.06, 2), "X": 3.2, "2": 3.1})  # local 6% por encima de lo justo
    out = service.apply_reference(evals, ref, 100000)
    best = out[0]
    assert best["market"] == "1" and best["value"] and best["stake"] > 0 and best["source"] == "pinnacle"
    assert not any(e["value"] for e in out[1:])
    v = service._verdict(out, 100000, "Man United", "Tottenham", ref)
    assert v["status"] == "apostar" and v["source"] == "pinnacle" and v["ref_odds"] == 2.10


def test_sin_pinnacle_no_recomienda_apostar():
    evals = _evals({"1": 2.5, "X": 3.2, "2": 3.0})
    evals[0].update(value=True, stake=5000, edge=0.2)  # aunque el modelo vea "valor"
    out = service.apply_reference(evals, None, 100000)
    assert not any(e["value"] for e in out)
    v = service._verdict(out, 100000, "A", "B", None)
    assert v["status"] == "no_apostar" and v["reason"] == "sin_referencia"


def test_sin_clave_no_consulta(monkeypatch):
    monkeypatch.delenv("ODDS_API_KEY", raising=False)
    assert not sharp.enabled() and sharp.league_odds("fd:E0") == []
