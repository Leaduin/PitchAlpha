"""Resultados reales: liquida predicciones y apuestas con el marcador oficial
(ESPN) despues de cada partido, mide el rendimiento y ajusta el modelo.
"""
from __future__ import annotations

import math
import threading
from datetime import date, datetime, timedelta

import pandas as pd

from app import betting, config, db

_lock = threading.Lock()
MIN_FOR_CALIBRATION = 30


def outcome_won(market: str, hg: int, ag: int) -> bool | None:
    total = hg + ag
    if market in ("1", "X", "2", "1X", "X2", "12"):
        return {"1": hg > ag, "X": hg == ag, "2": hg < ag, "1X": hg >= ag, "X2": hg <= ag, "12": hg != ag}[market]
    if market == "BTTS_SI":
        return hg > 0 and ag > 0
    if market == "BTTS_NO":
        return not (hg > 0 and ag > 0)
    if market.startswith(("OVER_", "UNDER_")):
        kind, line = market.split("_")
        return total > float(line) if kind == "OVER" else total < float(line)
    return None


def _parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return pd.to_datetime(s, utc=True).to_pydatetime()
    except (ValueError, TypeError):
        return None


def settle_pending() -> dict:
    """Busca el resultado real de cada prediccion pendiente. Devuelve un resumen."""
    from app import service
    from app.data import espn

    with _lock:
        pending = db.pending_predictions()
        done, discarded, bets_settled, voided, leagues_changed = 0, 0, 0, 0, set()
        now = datetime.now().astimezone()
        today = date.today()
        name_maps: dict[str, dict] = {}

        for p in pending:
            lg = config.LEAGUE_BY_KEY.get(p["league"])
            if not lg or not lg.get("espn"):
                continue
            created = _parse_dt(p["created_at"] + ":00-05:00") or now
            kick = _parse_dt(p.get("kickoff"))
            start = (kick or created).date() - timedelta(days=1)
            if start > today:
                continue
            end = min(today, start + timedelta(days=21))
            rows = espn._range(lg["espn"], start, end, workers=6)

            if p["league"] not in name_maps:  # nombre ESPN -> nombre del modelo
                try:
                    name_maps[p["league"]] = {m["name"]: t for t, m in service.crests(p["league"]).items()}
                except Exception:  # noqa: BLE001
                    name_maps[p["league"]] = {}
            back = name_maps[p["league"]]

            matched = False
            for r in rows:
                if not r.get("completed") or r.get("hg") in (None, "") or r.get("ag") in (None, ""):
                    continue
                if any(w in (r.get("detail") or "").lower() for w in ("penal", "extra")):
                    continue
                if back.get(r["home"], r["home"]) != p["home"] or back.get(r["away"], r["away"]) != p["away"]:
                    continue
                ev_dt = _parse_dt(r["date"])
                if ev_dt and ev_dt < created - timedelta(hours=3):
                    # El partido ya se habia jugado cuando se hizo el analisis: no cuenta
                    db.delete_prediction(p["id"], any_user=True)
                    discarded += 1
                    break
                hg, ag = int(r["hg"]), int(r["ag"])
                db.finish_prediction(p["id"], hg, ag)
                db.set_setting(f"pred_event:{p['id']}", r["id"])  # para la revision "por que"
                matched = True
                done += 1
                leagues_changed.add(p["league"])
                for b in db.pending_bets_for(p["id"]):
                    won = outcome_won(b.get("market_code") or "", hg, ag)
                    if won is not None:
                        db.settle(b["id"], "ganada" if won else "perdida", auto=True, any_user=True)
                        bets_settled += 1
                break
            else:
                # Aplazado o cancelado: 5 dias despues de su fecha (21 si no tenia) sin marcador = no se jugo
                limit = (kick + timedelta(days=5)) if kick else (created + timedelta(days=21))
                if not matched and now > limit:
                    db.void_prediction(p["id"])
                    voided += 1

        # Reentrenar con los resultados nuevos en el proximo analisis
        for key in leagues_changed:
            service._cache.pop(key, None)
        calib = calibrate() if done else db.get_setting("calibration")
        return {"settled": done, "discarded": discarded, "bets_settled": bets_settled, "voided": voided,
                "pending": len(pending) - done - discarded - voided, "calibration": calib}


def _outcome_idx(hg: int, ag: int) -> int:
    return 0 if hg > ag else (1 if hg == ag else 2)


def calibrate() -> dict:
    """Elige cuanto confiar en nuestras estadisticas vs. el mercado usando
    solo predicciones reales ya terminadas (menor log-loss = mejor)."""
    rows = []
    for p in db.finished_predictions(all_users=True):  # la calibracion aprende de todos
        mp, o = p["model_probs"], p["odds"]
        if all(k in mp for k in ("1", "X", "2")) and all(o.get(k) for k in ("1", "X", "2")):
            fair = betting.remove_margin([o["1"], o["X"], o["2"]])
            rows.append(([mp["1"], mp["X"], mp["2"]], fair, _outcome_idx(p["hg"], p["ag"])))
    info = {"n": len(rows), "min": MIN_FOR_CALIBRATION, "updated": datetime.now().isoformat(timespec="minutes")}
    if len(rows) < MIN_FOR_CALIBRATION:
        info["status"] = "esperando"
        db.set_setting("calibration", info)
        return info

    def logloss(w):
        return sum(-math.log(max(w * m[k] + (1 - w) * f[k], 1e-9)) for m, f, k in rows) / len(rows)

    grid = [i / 20 for i in range(21)]
    scores = {w: logloss(w) for w in grid}
    best = min(scores, key=scores.get)
    info.update({"status": "ajustado", "w_model": best,
                 "logloss_best": round(scores[best], 4),
                 "logloss_solo_estadisticas": round(scores[1.0], 4),
                 "logloss_solo_betplay": round(scores[0.0], 4)})
    db.set_setting("w_model", best)
    db.set_setting("calibration", info)
    return info


def current_w_model() -> float:
    return float(db.get_setting("w_model", 0.6))


def report(user_id: str | None = None) -> dict:
    fin = db.finished_predictions(user_id)
    n = len(fin)
    hits, brier_us, brier_bp, n_bp = 0, 0.0, 0.0, 0
    buckets = [[0.0, 0, 0] for _ in range(5)]  # suma p, veces, ocurrio
    edges = [0, .2, .35, .5, .65, 1.01]
    rec_n = rec_w = 0
    rec_pnl = 0.0
    ou_n = ou_hits = 0
    for p in fin:
        k = _outcome_idx(p["hg"], p["ag"])
        pr = [p["probs"].get(x, p["model_probs"].get(x, 0)) for x in ("1", "X", "2")]
        if max(range(3), key=lambda i: pr[i]) == k:
            hits += 1
        brier_us += sum((pr[i] - (i == k)) ** 2 for i in range(3))
        o = p["odds"]
        if all(o.get(x) for x in ("1", "X", "2")):
            f = betting.remove_margin([o["1"], o["X"], o["2"]])
            brier_bp += sum((f[i] - (i == k)) ** 2 for i in range(3))
            n_bp += 1
        for i in range(3):
            b = next(j for j in range(5) if edges[j] <= pr[i] < edges[j + 1])
            buckets[b][0] += pr[i]
            buckets[b][1] += 1
            buckets[b][2] += int(i == k)
        if p.get("verdict_market") and p.get("verdict_odds"):
            won = outcome_won(p["verdict_market"], p["hg"], p["ag"])
            rec_n += 1
            rec_w += int(bool(won))
            rec_pnl += (p["verdict_odds"] - 1) if won else -1
        po = p["probs"].get("OVER_2.5", p["model_probs"].get("OVER_2.5"))
        if po is not None:
            ou_n += 1
            ou_hits += int((po >= 0.5) == (p["hg"] + p["ag"] > 2.5))

    labels = ["0–20%", "20–35%", "35–50%", "50–65%", "65–100%"]
    calib_table = [{"rango": labels[j], "veces": c, "predicho": round(s / c, 3) if c else None,
                    "real": round(h / c, 3) if c else None} for j, (s, c, h) in enumerate(buckets)]
    return {
        "terminados": n,
        "pendientes": db.count_pending(user_id),
        "acierto_mas_probable": round(hits / n, 4) if n else None,
        "brier_nuestro": round(brier_us / n, 4) if n else None,
        "brier_betplay": round(brier_bp / n_bp, 4) if n_bp else None,
        "con_cuotas": n_bp,
        "recomendaciones": {"n": rec_n, "ganadas": rec_w, "roi": round(rec_pnl / rec_n, 4) if rec_n else None,
                            "unidades": round(rec_pnl, 2)},
        "goles_25": {"n": ou_n, "acierto": round(ou_hits / ou_n, 4) if ou_n else None},
        "calibracion": calib_table,
        "ajuste": db.get_setting("calibration", {"n": 0, "min": MIN_FOR_CALIBRATION, "status": "esperando"}),
        "w_model": current_w_model(),
        "predicciones": [{
            "id": p["id"], "league": p["league"], "home": p["home"], "away": p["away"],
            "home_name": p.get("home_name") or p["home"], "away_name": p.get("away_name") or p["away"],
            "kickoff": p.get("kickoff"), "status": p["status"], "hg": p["hg"], "ag": p["ag"],
            "probs": {x: p["probs"].get(x, p["model_probs"].get(x)) for x in ("1", "X", "2")},
            "verdict_market": p.get("verdict_market"), "verdict_odds": p.get("verdict_odds"),
            "verdict_won": outcome_won(p["verdict_market"], p["hg"], p["ag"])
            if p["status"] == "terminado" and p.get("verdict_market") else None,
            "updated_at": p["updated_at"], "settled_at": p.get("settled_at"),
        } for p in db.list_predictions(user_id)],
    }


def start_background(interval_min: int = 30) -> None:
    """Revisa resultados al arrancar y luego cada `interval_min` minutos."""
    def loop():
        import time
        while True:
            try:
                settle_pending()
            except Exception as e:  # noqa: BLE001
                print("[resultados] error:", e)
            time.sleep(interval_min * 60)
    threading.Thread(target=loop, daemon=True).start()
