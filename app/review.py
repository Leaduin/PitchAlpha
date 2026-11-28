"""Revision despues del partido: compara lo que dijimos con lo que paso de verdad
y explica, en simple, por que acertamos o fallamos.

Usa solo datos: nuestras probabilidades guardadas, la forma previa de los equipos,
las cuotas que se vieron y las estadisticas oficiales del partido (ESPN).
"""
from __future__ import annotations

from datetime import timedelta

import pandas as pd

from app import config, db, results, service

PICKS = ("1", "X", "2")


def _int(x) -> int:
    try:
        return int(float(str(x).replace("%", "")))
    except (TypeError, ValueError):
        return 0


def _c100(p: float | None) -> int:
    return round((p or 0) * 100)


def _find_event(pred: dict) -> dict | None:
    """Partido de ESPN que corresponde a la prediccion (por nombres y fecha)."""
    from app.data import espn
    lg = config.LEAGUE_BY_KEY.get(pred["league"])
    if not lg or not lg.get("espn"):
        return None
    ev_id = db.get_setting(f"pred_event:{pred['id']}")
    if ev_id:
        return {"id": ev_id}
    ref = pd.to_datetime(pred.get("kickoff") or pred.get("settled_at") or pred["created_at"], utc=True)
    start, end = (ref - timedelta(days=2)).date(), (ref + timedelta(days=3)).date()
    rows = espn._range(lg["espn"], start, end, workers=4)
    back = {m["name"]: t for t, m in service.crests(pred["league"]).items()}
    for r in rows:
        if back.get(r["home"], r["home"]) == pred["home"] and back.get(r["away"], r["away"]) == pred["away"] \
                and r.get("completed"):
            db.set_setting(f"pred_event:{pred['id']}", r["id"])
            return r
    return None


def _form_before(pred: dict) -> dict:
    """Racha de cada equipo con los partidos ANTERIORES al juego (sin mirar el resultado)."""
    try:
        _, df = service.get_model(pred["league"])
    except Exception:  # noqa: BLE001
        return {}
    ref = pd.to_datetime(pred.get("kickoff") or pred["created_at"], utc=True).tz_localize(None).normalize()
    past = df[df["date"] < ref]
    out = {}
    for side, team in (("home", pred["home"]), ("away", pred["away"])):
        f = service.team_form(past, team)
        out[side] = {"racha": f.get("racha", ""), "gf": f.get("goles_favor", 0), "ga": f.get("goles_contra", 0)}
    return out


def _chances(stats: dict, side: str) -> float:
    """Peligro generado: tiros al arco pesan mucho mas que tiros desviados."""
    on = stats.get("shotsOnTarget", {}).get(side, 0)
    tot = stats.get("totalShots", {}).get(side, 0)
    return 0.30 * on + 0.06 * max(tot - on, 0)


def build(pred: dict) -> dict:
    """Arma la revision de una prediccion terminada."""
    from app.data import espn
    home, away = pred.get("home_name") or pred["home"], pred.get("away_name") or pred["away"]
    name = {"1": home, "2": away, "X": "el empate"}
    hg, ag = int(pred["hg"]), int(pred["ag"])
    actual = "1" if hg > ag else ("X" if hg == ag else "2")
    probs = {k: float(pred["probs"].get(k, 0)) for k in PICKS}
    pick = max(probs, key=probs.get)
    p_pick, p_actual = probs[pick], probs[actual]

    stats_raw, events = {}, []
    ev = _find_event(pred)
    lg = config.LEAGUE_BY_KEY.get(pred["league"]) or {}
    if ev and lg.get("espn"):
        sm = espn.summary(lg["espn"], ev["id"])
        for s in sm.get("stats", []):
            stats_raw[s["key"]] = {"label": s["label"], "home": _int(s["home"]), "away": _int(s["away"])}
        events = [e for e in sm.get("events", []) if e["kind"] in ("gol", "roja")]

    ch_h, ch_a = _chances(stats_raw, "home"), _chances(stats_raw, "away")
    on_h = stats_raw.get("shotsOnTarget", {}).get("home", 0)
    on_a = stats_raw.get("shotsOnTarget", {}).get("away", 0)
    has_stats = bool(stats_raw.get("totalShots"))
    if not has_stats:
        better = None
    elif ch_h - ch_a >= 0.6 and on_h - on_a >= 2:
        better = "1"
    elif ch_a - ch_h >= 0.6 and on_a - on_h >= 2:
        better = "2"
    else:
        better = "X"  # parejo

    reds = [e for e in events if e["kind"] == "roja"]
    goals = [e for e in events if e["kind"] == "gol"]

    def minute(e) -> int:
        return _int(str(e.get("min", "0")).split("'")[0].split("+")[0])

    def shots_txt(side_code: str) -> str:
        if not has_stats:
            return ""
        s = "home" if side_code == "1" else "away"
        o = "away" if s == "home" else "home"
        return (f"{name[side_code]} tuvo {stats_raw['shotsOnTarget'][s]} tiros al arco contra "
                f"{stats_raw['shotsOnTarget'][o]}")

    reasons: list[str] = []
    hit = pick == actual
    # Expulsion temprana que cambio el partido
    early_red = next((e for e in reds if minute(e) <= 70), None)
    red_team_code = ("1" if early_red["side"] == "home" else "2") if early_red else None

    if hit:
        if better in (pick, None) or (pick == "X" and better == "X"):
            tone, title = "ok", "Acertamos: el partido fue como lo vimos"
            if pick != "X" and has_stats:
                reasons.append(f"{shots_txt(pick)}: el dominio que esperábamos se vio en la cancha.")
        else:
            tone, title = "lucky", "Acertamos, pero con algo de suerte"
            if better and better != "X":
                reasons.append(f"El resultado salió, pero {shots_txt(better)}. "
                               "El rival generó más peligro del que esperábamos.")
            else:
                reasons.append("El partido fue más parejo de lo que decían los números; se definió por detalles.")
    else:
        if early_red and (red_team_code == pick or pick == "X"):
            tone, title = "unlucky", "Fallamos: una expulsión cambió el partido"
            reasons.append(f"{name[red_team_code]} se quedó con uno menos al minuto {minute(early_red)} "
                           f"({early_red.get('player') or 'expulsión'}). Eso no se puede prever antes del partido.")
        elif better == pick and pick != "X":
            tone, title = "unlucky", "Fallamos, pero la lectura no estaba mal"
            reasons.append(f"{shots_txt(pick)}: generó más ocasiones, como esperábamos, pero no las convirtió.")
        elif better and better == actual and actual != "X":
            tone, title = "miss", f"Fallamos: {name[actual]} fue mejor de lo que esperábamos"
            reasons.append(f"{shots_txt(actual)}. Le dábamos solo {_c100(p_actual)} de cada 100 y jugó claramente mejor.")
        else:
            tone, title = "miss", "Fallamos en un partido parejo"
            if has_stats:
                reasons.append(f"Las ocasiones fueron parecidas ({on_h} tiros al arco contra {on_a}); "
                               "se definió por detalles.")
        if goals:
            last = goals[-1]
            if minute(last) >= 80:
                reasons.append(f"El gol que decidió llegó al minuto {minute(last)}.")

    # Lo que dijimos antes, con el porqué
    before = [f"Le dábamos a {name[pick]} {_c100(p_pick)} de cada 100 "
              f"(local {_c100(probs['1'])} · empate {_c100(probs['X'])} · visitante {_c100(probs['2'])})."]
    form = _form_before(pred)
    if form:
        before.append(f"Antes del partido: {home} venía con {_racha_txt(form['home']['racha'])} y "
                      f"{away} con {_racha_txt(form['away']['racha'])}.")
    odds = pred.get("odds") or {}
    if all(odds.get(k) for k in PICKS):
        fav_bp = min(PICKS, key=lambda k: odds[k])
        txt = f"En BetPlay el favorito era {name[fav_bp]} (cuota {odds[fav_bp]})"
        if fav_bp != pick:
            txt += "; nosotros veíamos otra cosa" + (" y BetPlay tuvo razón." if fav_bp == actual else ".")
        else:
            txt += ", igual que para nosotros."
        before.append(txt)

    bet = None
    if pred.get("verdict_market"):
        won = results.outcome_won(pred["verdict_market"], hg, ag)
        vo = pred.get("verdict_odds")
        p_v = float(pred["probs"].get(pred["verdict_market"], 0))
        bet = {"market": service.market_name(pred["verdict_market"], home, away), "odds": vo, "won": won,
               "why": (f"Recomendamos apostar porque calculábamos {_c100(p_v)} de cada 100 y la cuota "
                       f"{vo} suponía {_c100(1 / vo) if vo else 0}: BetPlay pagaba más de lo justo.")}

    lesson = (f"Un {_c100(p_pick)} de cada 100 significa que unos {10 - round(p_pick * 10)} de cada 10 partidos así "
              "terminan distinto. Un solo resultado no dice si el sistema funciona; lo dice el total de muchos partidos.")
    if not hit and p_actual < 0.25:
        lesson = (f"Pasó lo poco probable ({_c100(p_actual)} de cada 100). Pasa a veces: por eso nunca se apuesta "
                  "más de lo que se puede perder. " + lesson)

    stats_out = [{"label": v["label"], "home": v["home"], "away": v["away"]}
                 for k, v in stats_raw.items() if k in ("possessionPct", "totalShots", "shotsOnTarget",
                                                        "wonCorners", "redCards")]
    return {
        "id": pred["id"], "hit": hit, "tone": tone, "title": title,
        "home": home, "away": away, "hg": hg, "ag": ag,
        "pick": pick, "pick_name": service.market_name(pick, home, away), "p_pick": round(p_pick, 4),
        "actual_name": service.market_name(actual, home, away), "p_actual": round(p_actual, 4),
        "probs": probs, "before": before, "reasons": reasons, "lesson": lesson, "bet": bet,
        "stats": stats_out, "events": [{"min": e["min"], "kind": e["kind"], "side": e["side"],
                                        "player": e.get("player", ""), "own": e.get("own"), "pen": e.get("pen")}
                                       for e in events],
        "has_stats": has_stats,
    }


def _racha_txt(racha: str) -> str:
    if not racha:
        return "pocos partidos"
    g, e, p = racha.count("G"), racha.count("E"), racha.count("P")

    def pl(n: int, w: str) -> str:
        return f"{n} {w}" + ("" if n == 1 else "s")
    return f"{pl(g, 'ganado')}, {pl(e, 'empatado')} y {pl(p, 'perdido')} en sus últimos {len(racha)}"


def get(pred_id: int, user_id: str | None = None) -> dict:
    preds = [p for p in db.list_predictions(user_id, limit=500) if p["id"] == pred_id]
    if not preds:
        raise KeyError("No encontré ese pronóstico")
    p = preds[0]
    if p["status"] != "terminado":
        raise ValueError("El partido todavía no termina")
    cached = db.get_setting(f"review2:{pred_id}")
    if cached and cached.get("has_stats"):
        return cached
    out = build(p)
    db.set_setting(f"review2:{pred_id}", out)
    return out
