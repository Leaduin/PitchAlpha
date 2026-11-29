"""Orquestacion: carga datos, entrena/cachea modelos y arma el analisis."""
from __future__ import annotations

import time

import pandas as pd

from app import betting, config, db, llm
from app.data import api_football, espn, fixtures, historical, names, sharp
from app.model import xg
from app.model.dixon_coles import DixonColes

_cache: dict[str, tuple[float, DixonColes, pd.DataFrame]] = {}
MODEL_TTL = 6 * 3600


def leagues() -> list[dict]:
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:
        metas = list(ex.map(lambda lg: espn.league_meta(lg["espn"]) if lg.get("espn") else {}, config.LEAGUES))
    out = []
    for lg, meta in zip(config.LEAGUES, metas):
        country, _, name = lg["name"].partition(" · ")
        out.append({"key": lg["key"], "name": lg["name"], "country": country, "short": name or country,
                    "available": True, "backtest": lg["key"].startswith("fd:"), **meta})
    return out


_prefetched: set[str] = set()


def _prefetch_logos(slug: str, meta: list[dict]) -> None:
    """Descarga en segundo plano todos los escudos de la liga (una sola vez)."""
    if slug in _prefetched:
        return
    _prefetched.add(slug)
    import threading
    from concurrent.futures import ThreadPoolExecutor

    def run():
        paths = {p for m in meta for p in (m.get("logo"), m.get("logo_dark")) if p}
        with ThreadPoolExecutor(8) as ex:
            ex.map(lambda p: espn.image(*p.removeprefix("/img/").removesuffix(".png").split("/")), paths)

    threading.Thread(target=run, daemon=True).start()


def match_center(league_key: str, home: str, away: str, event_id: str | None = None) -> dict:
    """Alineaciones (confirmadas o habituales), bajas, estadisticas, eventos y estado en vivo."""
    from concurrent.futures import ThreadPoolExecutor
    lg = config.LEAGUE_BY_KEY.get(league_key)
    if not lg or not lg.get("espn"):
        return {"found": False}
    slug = lg["espn"]
    cr = crests(league_key)
    eh, ea = (cr.get(home) or {}).get("name", home), (cr.get(away) or {}).get("name", away)

    ev = None
    if event_id:
        ev = {"id": event_id}
    else:
        ev = espn.find_event(slug, eh, ea)
    with ThreadPoolExecutor(3) as ex:
        f_sum = ex.submit(espn.summary, slug, ev["id"]) if ev else None
        f_hh = ex.submit(espn.habitual_xi, slug, eh)
        f_ha = ex.submit(espn.habitual_xi, slug, ea)
        sm = f_sum.result() if f_sum else {}
        hab = {"home": f_hh.result(), "away": f_ha.result()}

    lineups = sm.get("lineups", {})
    confirmed = all(len((lineups.get(s) or {}).get("starters", [])) >= 11 for s in ("home", "away"))
    missing = {}
    for side in ("home", "away"):
        xi = {p["name"] for p in (lineups.get(side) or {}).get("starters", [])}
        regulars = hab[side]["players"]
        missing[side] = [p for p in regulars if p["name"] not in xi] if confirmed else []
    status = sm.get("status") or {}
    if status.get("state") == "post":
        # El partido termino: liquidar predicciones/apuestas sin esperar al ciclo de 30 min
        import threading
        from app import results
        threading.Thread(target=results.settle_pending, daemon=True).start()
    return {"found": bool(ev), "event_id": ev["id"] if ev else None, "status": status,
            "confirmed": confirmed, "lineups": lineups if confirmed else {},
            "habitual": hab, "missing": missing,
            "stats": sm.get("stats", []), "events": sm.get("events", [])}


_find_cache: dict[tuple, tuple[float, dict | None]] = {}
_week_cache: dict[str, tuple[float, list]] = {}


def _find_cached(home: str, away: str) -> dict | None:
    key = (home.strip().lower(), away.strip().lower())
    hit = _find_cache.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    try:
        res = find_match(home, away)
    except ValueError:
        res = None
    _find_cache[key] = (time.time(), res)
    return res


def prewarm(sleep_between: float = 1.0) -> None:
    """Deja listas todas las ligas (historial, modelo, escudos y partidos) al arrancar el servidor,
    para que nadie espere minutos. Colombia primero."""
    keys = [lg["key"] for lg in config.LEAGUES]
    for key in keys:
        t0 = time.time()
        try:
            _week_cached(key)
            crests(key)
            print(f"[precalentar] {key} listo en {time.time() - t0:.0f}s")
        except Exception as e:  # noqa: BLE001
            print(f"[precalentar] {key} falló: {e}")
        time.sleep(sleep_between)


_week_locks: dict[str, "threading.Lock"] = {}


def _week_cached(league_key: str) -> list:
    """Partidos de la liga con caché de 10 min. Si otro hilo ya los está calculando (p. ej. el
    precalentado al arrancar), espera ese resultado en vez de calcularlos dos veces."""
    import threading
    hit = _week_cache.get(league_key)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    lock = _week_locks.setdefault(league_key, threading.Lock())
    with lock:
        hit = _week_cache.get(league_key)
        if hit and time.time() - hit[0] < 600:
            return hit[1]
        try:
            w = week(league_key)
        except Exception as e:  # noqa: BLE001 - un fallo no se guarda como "sin partidos"
            print(f"[semana] {league_key} falló: {e}")
            return hit[1] if hit else []
        _week_cache[league_key] = (time.time(), w)
        return w


def _espn_logo(path: str | None) -> str | None:
    """Ruta /img/... -> URL https de ESPN (la extension corre dentro de BetPlay, en https)."""
    if not path:
        return None
    kind, variant, img = path.removeprefix("/img/").removesuffix(".png").split("/")
    return f"https://a.espncdn.com/combiner/i?img=/i/{kind}/soccer/{variant}/{img}.png&w=64&h=64"


def quick(home: str, away: str, odds: dict[str, float], save: bool = False,
          bankroll: float | None = None, start: str | None = None, user_id: str | None = None) -> dict:
    """Respuesta compacta para la extension de BetPlay: a quien apostar, en simple."""
    fm = _find_cached(home, away)
    if not fm:
        return {"ok": False, "reason": "liga_no_disponible",
                "message": "Todavía no analizamos esta liga o no reconocimos los equipos."}
    lg, h, a = fm["league"], fm["home"], fm["away"]
    # Lo que la extension ve en BetPlay queda disponible en el sitio (cuotas que se llenan solas)
    try:
        db.save_bp_odds(lg, h, a, {k: float(v) for k, v in odds.items() if v and v > 1}, start)
    except Exception:  # noqa: BLE001
        pass
    f = next((x for x in _week_cached(lg) if x["home"] == h and x["away"] == a), None)
    an = analyze(lg, h, a, odds, bankroll, consensus=(f or {}).get("consensus") or None,
                 kickoff=(f or {}).get("date") if f and not f.get("postponed") else None, save=save,
                 user_id=user_id)
    p, v = an["prediction"], an["verdict"]
    fin = {e["market"]: e["p_final"] for e in an["evaluation"]}
    pr = {k: fin.get(k, p["markets"][k]) for k in ("1", "X", "2")}
    top = max(pr, key=pr.get)
    dh, da = an["display"][h], an["display"][a]
    if pr["X"] >= max(pr["1"], pr["2"]) or (max(pr["1"], pr["2"]) < 0.42 and pr["X"] >= 0.28):
        pick = {"kind": "draw", "market": top, "title": "Partido parejo: el empate es muy posible"}
    else:
        fav = "1" if pr["1"] >= pr["2"] else "2"
        team = dh if fav == "1" else da
        pick = {"kind": "fav" if pr[fav] >= 0.5 else "lean", "market": fav,
                "title": f"Favorito: {team}" if pr[fav] >= 0.5 else f"Ligera ventaja para {team}"}
    cr = crests(lg)
    lgname = config.LEAGUE_BY_KEY[lg]["name"]
    verdict = {"status": v["status"], "source": v.get("source", "modelo")}
    if v["status"] == "apostar":
        verdict.update({k: v[k] for k in ("market", "name", "odds", "stake", "pct_bankroll", "p_ours", "p_book", "fair_odds", "ref_odds")})
    elif v["status"] == "no_apostar":
        c = v["closest"]
        thr = config.SHARP_MIN_EDGE if v.get("source") == "pinnacle" else config.MIN_EDGE
        verdict.update({"closest": c["name"], "odds": c["odds"], "p_ours": c["p_ours"], "reason": v.get("reason"),
                        "ref_odds": c.get("ref_odds"), "min_odds": round((1 + thr) / c["p_ours"], 2)})
    return {
        "ok": True, "league": lg, "league_name": lgname, "home": h, "away": a,
        "home_name": dh, "away_name": da,
        "home_logo": _espn_logo((cr.get(h) or {}).get("logo")), "away_logo": _espn_logo((cr.get(a) or {}).get("logo")),
        "verdict": verdict, "probs": {k: round(x, 4) for k, x in pr.items()}, "pick": pick,
        "prediction_id": an.get("prediction_id"), "reference": an.get("reference"),
    }


def quick_batch(items: list[dict], bankroll: float | None = None) -> list[dict]:
    out = []
    for it in items[:40]:
        try:
            r = quick(it["home"], it["away"], it.get("odds") or {}, save=False, bankroll=bankroll, start=it.get("start"))
        except Exception as e:  # noqa: BLE001
            r = {"ok": False, "reason": "error", "message": str(e)}
        r["key"] = it.get("key")
        out.append(r)
    return out


def find_match(home: str, away: str) -> dict:
    """Encuentra liga y nombres del modelo a partir de los nombres que muestra BetPlay."""
    from concurrent.futures import ThreadPoolExecutor
    leagues_ = [lg for lg in config.LEAGUES if lg.get("espn")]
    with ThreadPoolExecutor(8) as ex:
        metas = list(ex.map(lambda lg: espn.teams_meta(lg["espn"]), leagues_))
    for lg, meta in zip(leagues_, metas):
        m = names.matcher([t["name"] for t in meta])
        h, a = m(home), m(away)
        if not h or not a or h == a:
            continue
        # Traducir el nombre ESPN al nombre interno del modelo
        back = {v["name"]: k for k, v in crests(lg["key"]).items()}
        mh, ma = back.get(h), back.get(a)
        if mh and ma:
            return {"league": lg["key"], "home": mh, "away": ma}
    raise ValueError(f"No encontré '{home}' vs '{away}' en las ligas disponibles")


def crests(league_key: str) -> dict:
    """Escudo/colores por equipo, usando los nombres del modelo como clave."""
    lg = config.LEAGUE_BY_KEY.get(league_key)
    if not lg or not lg.get("espn"):
        return {}
    meta = espn.teams_meta(lg["espn"])
    _prefetch_logos(lg["espn"], meta)
    match = names.matcher([m["name"] for m in meta])
    by_name = {m["name"]: m for m in meta}
    out = {}
    for team in current_teams(league_key):
        hit = match(team)
        if hit:
            out[team] = by_name[hit]
    return out


def load_data(league_key: str) -> pd.DataFrame:
    src, lid = league_key.split(":", 1)
    if src == "fd":
        return historical.load_league(lid)
    if src == "fx":
        return historical.load_extra(lid)
    if src == "es":
        return espn.history(lid)
    if src == "af":
        return api_football.load_league(int(lid))
    raise ValueError("Liga invalida")


def get_model(league_key: str) -> tuple[DixonColes, pd.DataFrame]:
    hit = _cache.get(league_key)
    if hit and time.time() - hit[0] < MODEL_TTL:
        return hit[1], hit[2]
    df = load_data(league_key)
    model = DixonColes(xg_weight=config.XG_WEIGHT).fit(df, ref_date=pd.Timestamp.now().normalize())
    if model.xg_used:
        df = xg.add_xg(df, model.xg_coef)
    _cache[league_key] = (time.time(), model, df)
    return model, df


def current_teams(league_key: str) -> list[str]:
    _, df = get_model(league_key)
    last = df[df["season"] == df["season"].max()]
    return sorted(set(last["home"]) | set(last["away"]))


def week(league_key: str) -> list[dict]:
    """Proximos partidos (ESPN) con nombres del modelo y cuotas de otras casas si existen."""
    lg = config.LEAGUE_BY_KEY.get(league_key)
    if not lg:
        raise ValueError("Liga invalida")
    src, lid = league_key.split(":", 1)
    match = names.matcher(current_teams(league_key))

    # Cuotas de ~8 casas (football-data), indexadas por (local, visitante) del modelo
    odds_rows = fixtures.upcoming(lid) if src == "fd" else (
        fixtures.upcoming_extra(lg["fx_country"]) if lg.get("fx_country") else [])
    odds_idx = {}
    for f in odds_rows:
        h, a = match(f["home"]), match(f["away"])
        if h and a:
            odds_idx[(h, a)] = f

    out, seen = [], set()
    try:
        espn_rows = espn.upcoming(lg["espn"]) if lg.get("espn") else []
    except Exception:  # noqa: BLE001 - si ESPN falla seguimos con football-data
        espn_rows = []
    for f in espn_rows:
        h, a = match(f["home"]), match(f["away"])
        if not h or not a or h == a or (h, a) in seen:
            continue
        seen.add((h, a))
        o = odds_idx.get((h, a), {})
        item = {"date": f["date"], "home": h, "away": a, "postponed": f.get("postponed", False),
                "espn_id": f.get("id"), "consensus": o.get("consensus", {}), "best": o.get("best", {})}
        if f.get("live"):
            item.update({"live": True, "hg": f.get("hg"), "ag": f.get("ag"), "clock": f.get("clock")})
        out.append(item)
    # Partidos con cuotas que ESPN no trae
    for (h, a), f in odds_idx.items():
        if (h, a) not in seen and f.get("date"):
            out.append({"date": f["date"], "home": h, "away": a,
                        "consensus": f["consensus"], "best": f["best"]})
    # En vivo primero, luego programados por fecha; los aplazados al final
    return sorted(out, key=lambda f: (not f.get("live", False), f.get("postponed", False), f["date"]))


def team_form(df: pd.DataFrame, team: str, n: int = 6) -> dict:
    games = df[(df["home"] == team) | (df["away"] == team)].tail(n)
    has_xg = "xg_h" in games.columns
    seq, gf, ga, xf, xa = [], 0, 0, 0.0, 0.0
    matches = []
    for _, g in games.iterrows():
        home = g["home"] == team
        f, a = (int(g["hg"]), int(g["ag"])) if home else (int(g["ag"]), int(g["hg"]))
        gf, ga = gf + f, ga + a
        r = "G" if f > a else ("E" if f == a else "P")
        seq.append(r)
        item = {"date": str(g["date"].date()), "rival": g["away"] if home else g["home"],
                "local": bool(home), "gf": f, "ga": a, "r": r}
        if has_xg:
            x1, x2 = (g["xg_h"], g["xg_a"]) if home else (g["xg_a"], g["xg_h"])
            xf, xa = xf + x1, xa + x2
            item["xgf"], item["xga"] = round(float(x1), 1), round(float(x2), 1)
        matches.append(item)
    out = {"racha": "".join(seq), "puntos": sum(3 if s == "G" else s == "E" for s in seq),
           "goles_favor": gf, "goles_contra": ga, "partidos": matches}
    if has_xg and matches:
        out["xg_favor"], out["xg_contra"] = round(xf, 1), round(xa, 1)
    return out


def head_to_head(df: pd.DataFrame, home: str, away: str, n: int = 5) -> list[dict]:
    m = df[((df["home"] == home) & (df["away"] == away)) | ((df["home"] == away) & (df["away"] == home))].tail(n)
    return [{"date": str(g["date"].date()), "home": g["home"], "away": g["away"],
             "hg": int(g["hg"]), "ag": int(g["ag"])} for _, g in m.iterrows()]


def market_name(mkt: str, home: str, away: str) -> str:
    return {"1": f"Gana {home}", "2": f"Gana {away}", "X": "Empate",
            "1X": f"{home} o empate", "X2": f"{away} o empate"}.get(mkt, betting.label(mkt))


def apply_reference(evals: list[dict], ref: dict | None, bankroll: float) -> list[dict]:
    """Con Pinnacle: la probabilidad es la de su cuota justa y solo hay valor si BetPlay paga más.
    Sin Pinnacle: el modelo informa quién es más probable, pero no recomienda apostar
    (en el backtest el modelo solo perdía frente al mercado)."""
    for e in evals:
        if ref and e["market"] in ref["fair"]:
            p = ref["fair"][e["market"]]
            ed = p * e["odds"] - 1
            ok = ed >= config.SHARP_MIN_EDGE
            e.update(p_market=p, p_final=p, fair_odds=round(1 / p, 2), edge=round(ed, 4), value=ok,
                     stake=betting.kelly_stake(p, e["odds"], bankroll) if ok else 0.0,
                     source="pinnacle", ref_odds=ref["odds"].get(e["market"]))
        else:
            e["source"] = "modelo"
            if ref or not config.MODEL_ONLY_BETS:
                e.update(value=False, stake=0.0)
    return sorted(evals, key=lambda r: -r["edge"])


def _verdict(evals: list[dict], bankroll: float, home: str, away: str, ref: dict | None = None) -> dict:
    if not evals:
        return {"status": "sin_cuotas"}
    best = next((e for e in evals if e["value"]), None)
    closest = next((e for e in evals if e["market"] in ("1", "X", "2")), evals[0])
    source = "pinnacle" if ref else "modelo"
    if not best:
        return {"status": "no_apostar", "source": source,
                "reason": None if ref or config.MODEL_ONLY_BETS else "sin_referencia",
                "closest": {
            "name": market_name(closest["market"], home, away), "odds": closest["odds"],
            "p_ours": closest["p_final"], "p_book": round(1 / closest["odds"], 4),
            "fair_odds": closest["fair_odds"], "ref_odds": closest.get("ref_odds")}}
    return {
        "status": "apostar", "source": best.get("source", source), "ref_odds": best.get("ref_odds"),
        "market": best["market"], "name": market_name(best["market"], home, away),
        "odds": best["odds"], "stake": best["stake"],
        "pct_bankroll": round(best["stake"] / bankroll, 4) if bankroll else 0,
        "p_ours": best["p_final"], "p_model": best["p_model"], "p_book": round(1 / best["odds"], 4),
        "p_consensus": round(1 / best["consensus_odds"], 4) if best.get("consensus_odds") else None,
        "consensus_odds": best.get("consensus_odds"),
        "fair_odds": best["fair_odds"], "edge": best["edge"],
        "expected_profit": round(best["stake"] * best["edge"], 0),
    }


def analyze(league_key: str, home: str, away: str, odds: dict[str, float],
            bankroll: float | None = None, w_model: float | None = None,
            fixture_id: int | None = None, consensus: dict[str, float] | None = None,
            kickoff: str | None = None, save: bool = True, user_id: str | None = None) -> dict:
    if home == away:
        raise ValueError("Elige dos equipos distintos")
    from app import results
    if w_model is None:
        w_model = results.current_w_model()  # ajustado con resultados reales
    model, df = get_model(league_key)
    bankroll = bankroll or config.BANKROLL
    pred = model.predict(home, away)
    try:
        cr = crests(league_key)
    except Exception:  # noqa: BLE001 - los nombres bonitos son opcionales
        cr = {}
    dh, da = (cr.get(home, {}).get("name") or home), (cr.get(away, {}).get("name") or away)
    evals = betting.evaluate(pred["markets"], odds, bankroll, w_model=w_model, reference_odds=consensus)
    ref = None
    if sharp.enabled() and sharp.supported(league_key):
        try:
            ref = sharp.for_match(league_key, [home, dh], [away, da], kickoff)
        except Exception:  # noqa: BLE001 - la referencia es opcional
            ref = None
    evals = apply_reference(evals, ref, bankroll)
    for e in evals:
        e["name"] = market_name(e["market"], dh, da)
        if bankroll >= 100_000 and e["stake"]:
            # Montos redondos, faciles de apostar (a la baja, nunca por encima del tope)
            e["stake"] = max(1000.0, (e["stake"] // 1000) * 1000)
    result = {
        "league": league_key,
        "prediction": pred,
        "fair_odds": {k: round(1 / v, 2) for k, v in pred["markets"].items() if v > 0},
        "evaluation": evals,
        "verdict": _verdict(evals, bankroll, dh, da, ref),
        "reference": ({"source": "Pinnacle", "odds": ref["odds"], "fair": ref["fair"], "updated": ref.get("updated")}
                      if ref else None),
        "reference_supported": sharp.enabled() and sharp.supported(league_key),
        "display": {home: dh, away: da},
        "form": {home: team_form(df, home), away: team_form(df, away)},
        "h2h": head_to_head(df, home, away),
        "model_info": {"matches_used": model.n_matches, "fitted_until": str(model.fitted_until.date()),
                       "xg_used": model.xg_used},
        "bankroll": bankroll,
    }
    if fixture_id and api_football.enabled():
        try:
            result["injuries"] = api_football.injuries(fixture_id)
        except Exception as e:  # noqa: BLE001 - contexto opcional
            result["injuries_error"] = str(e)
    result["model_info"]["w_model"] = w_model
    if save:
        # Registro real: se compara con el marcador oficial cuando termine el partido
        final = {**pred["markets"], **{e["market"]: e["p_final"] for e in evals}}
        v = result["verdict"]
        result["prediction_id"] = db.save_prediction(
            league_key, home, away, dh, da, kickoff,
            {k: round(float(p), 4) for k, p in final.items()},
            {k: round(float(p), 4) for k, p in pred["markets"].items()},
            odds, v.get("market") if v.get("status") == "apostar" else None,
            v.get("odds") if v.get("status") == "apostar" else None, user_id=user_id)
    return result


def explain(analysis: dict, api_key: str | None = None) -> dict:
    p = analysis["prediction"]
    disp = analysis.get("display", {})
    f = {disp.get(k, k): v for k, v in analysis["form"].items()}
    home, away = disp.get(p["home"], p["home"]), disp.get(p["away"], p["away"])

    def form_txt(t):
        d = f[t]
        s = f"ultimos {len(d['partidos'])}: {d['racha']} (G=gano, E=empato, P=perdio), goles {d['goles_favor']}-{d['goles_contra']}"
        if "xg_favor" in d:
            s += f", ocasiones de gol (xG) {d['xg_favor']}-{d['xg_contra']}"
        return s

    def c100(x):
        return f"{round(x * 100)} de cada 100" if x is not None else None

    v = analysis["verdict"]
    if v["status"] == "apostar":
        verdict = {"decision": "apostar", "apuesta": v["name"], "cuota_betplay": v["odds"],
                   "nuestras_estadisticas_solas": c100(v["p_model"]),
                   "nuestra_estimacion_final_mezclada_con_el_mercado": c100(v["p_ours"]),
                   "lo_que_supone_la_cuota_de_betplay": c100(v["p_book"]),
                   "cuota_justa_segun_nosotros": v["fair_odds"],
                   "cuota_promedio_otras_casas": v.get("consensus_odds"),
                   "monto_sugerido_cop": v["stake"]}
    elif v["status"] == "no_apostar":
        c = v["closest"]
        min_odds = round((1 + config.MIN_EDGE) / c["p_ours"], 2)
        verdict = {"decision": "no apostar",
                   "motivo": "ninguna cuota de BetPlay paga lo suficiente para compensar el riesgo",
                   "opcion_mas_cercana": c["name"], "cuota_betplay": c["odds"],
                   "nuestra_estimacion": c100(c["p_ours"]),
                   "cuota_minima_para_que_valga_la_pena": min_odds,
                   "explicacion": f"BetPlay paga {c['odds']} y haria falta {min_odds} o mas"}
    else:
        verdict = {"decision": "sin cuotas", "motivo": "el usuario no ingreso cuotas; solo describe el partido"}

    # Mismas probabilidades que muestra el veredicto (ajustadas con el mercado si hay cuotas)
    m = {**p["markets"], **{e["market"]: e["p_final"] for e in analysis["evaluation"]}}
    ctx = {
        "partido": f"{home} (local) vs {away} (visitante)",
        "goles_esperados": {home: p["xg_home"], away: p["xg_away"]},
        "nuestro_pronostico": {f"gana {home}": c100(m["1"]), "empate": c100(m["X"]),
                           f"gana {away}": c100(m["2"]), "mas de 2.5 goles": c100(m["OVER_2.5"]),
                           "ambos marcan": c100(m["BTTS_SI"])},
        "marcadores_probables": [s["score"] for s in p["top_scores"][:3]],
        "veredicto": verdict,
        "forma": {home: form_txt(home), away: form_txt(away)},
        "enfrentamientos_directos": [f"{h['date']}: {disp.get(h['home'], h['home'])} {h['hg']}-{h['ag']} {disp.get(h['away'], h['away'])}"
                                     for h in analysis["h2h"]],
        "bajas": analysis.get("injuries", "sin informacion: pedir al usuario que revise"),
    }
    # Alineaciones y estado del partido (ESPN)
    try:
        mc = match_center(analysis["league"], p["home"], p["away"])
        if mc.get("found"):
            lu = {}
            for side, name in (("home", home), ("away", away)):
                if mc["confirmed"]:
                    L = mc["lineups"][side]
                    lu[name] = {"alineacion": "confirmada", "formacion": L.get("formation"),
                                "titulares": [x["name"] for x in L["starters"]],
                                "titulares_habituales_que_NO_juegan": [x["name"] for x in mc["missing"][side]]}
                else:
                    lu[name] = {"alineacion": "aun no confirmada (se publica ~1 hora antes)",
                                "titulares_habituales": [x["name"] for x in mc["habitual"][side]["players"]]}
            ctx["alineaciones"] = lu
            st = mc.get("status") or {}
            if st.get("state") == "in":
                ctx["partido_en_vivo"] = f"{home} {st.get('hg')}-{st.get('ag')} {away}, {st.get('clock')}"
    except Exception:  # noqa: BLE001 - las alineaciones son contexto opcional
        pass
    return llm.explain(ctx, api_key=api_key)
