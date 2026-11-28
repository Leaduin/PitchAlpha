"""Resultados y programacion desde el feed publico de ESPN (sin clave).

No es una API oficial: si ESPN la cambia, este modulo puede dejar de funcionar.
Solo acepta consultas de un dia, asi que cada dia se guarda en cache
(los dias pasados no cambian y se guardan para siempre).
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import pandas as pd
import requests

from app.config import CACHE_DIR

BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard"
CACHE = CACHE_DIR / "espn"
CACHE.mkdir(exist_ok=True)


_saved: dict[str, dict] = {}  # historial guardado en la base, por liga (para no volver a descargarlo)


def _saved_hist(slug: str) -> dict:
    if slug not in _saved:
        try:
            from app import db
            _saved[slug] = db.get_setting(f"espn_hist:{slug}") or {}
        except Exception:  # noqa: BLE001 - sin base de datos seguimos solo con ESPN
            _saved[slug] = {}
    return _saved[slug]


def _from_saved(slug: str, d: date) -> list[dict] | None:
    """Partidos de un dia pasado tomados del historial guardado (None si no lo cubre)."""
    h = _saved_hist(slug)
    if not h.get("upto") or not h.get("since"):
        return None
    key = f"{d:%Y%m%d}"
    if not (h["since"] <= key <= h["upto"]):
        return None
    return [{k: v for k, v in r.items() if k != "qd"} for r in h.get("rows", []) if r.get("qd") == key]


def _day(slug: str, d: date) -> list[dict]:
    path = CACHE / f"{slug}_{d:%Y%m%d}.json"
    is_past = d < date.today() - timedelta(days=2)
    if is_past and not path.exists():
        hit = _from_saved(slug, d)
        if hit is not None:
            path.write_text(json.dumps(hit, ensure_ascii=False), encoding="utf-8")
            return hit
    # Hoy y ayer se refrescan cada 90 s para tener marcadores en vivo
    ttl = 90 if d >= date.today() - timedelta(days=1) and d <= date.today() else 2 * 3600
    if path.exists() and (is_past or time.time() - path.stat().st_mtime < ttl):
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        r = requests.get(BASE.format(slug=slug), params={"dates": f"{d:%Y%m%d}"}, timeout=20)
        events = r.json().get("events", []) if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        events = None
    if events is None:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    rows = [_parse(e) for e in events]
    rows = [x for x in rows if x]
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return rows


def _parse(e: dict) -> dict | None:
    try:
        c = e["competitions"][0]
        home = next(t for t in c["competitors"] if t["homeAway"] == "home")
        away = next(t for t in c["competitors"] if t["homeAway"] == "away")
        st = c.get("status", e.get("status", {}))["type"]
        return {
            "id": e["id"], "date": e["date"],
            "home": home["team"]["displayName"], "away": away["team"]["displayName"],
            "hg": home.get("score"), "ag": away.get("score"),
            "state": st.get("state"), "completed": bool(st.get("completed")),
            "detail": st.get("description", ""), "clock": st.get("shortDetail", ""),
        }
    except (KeyError, StopIteration, IndexError):
        return None


def _range(slug: str, start: date, end: date, workers: int = 8) -> list[dict]:
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    with ThreadPoolExecutor(workers) as ex:
        chunks = list(ex.map(lambda d: _day(slug, d), days))
    return [r for ch in chunks for r in ch]


def _range_tagged(slug: str, start: date, end: date, workers: int = 8) -> list[dict]:
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    with ThreadPoolExecutor(workers) as ex:
        chunks = list(ex.map(lambda d: [{**r, "qd": f"{d:%Y%m%d}"} for r in _day(slug, d)], days))
    return [r for ch in chunks for r in ch]


def _history_rows(slug: str, days: int) -> list[dict]:
    """Partidos de los ultimos `days` dias. Lo ya guardado en la base no se vuelve a descargar:
    solo se piden a ESPN los dias nuevos (y los 3 ultimos, por si corrigieron un marcador)."""
    today = date.today()
    start = today - timedelta(days=days)
    h = _saved_hist(slug)
    since, upto = h.get("since"), h.get("upto")
    if since and upto and since <= f"{start:%Y%m%d}":
        from_day = max(start, datetime.strptime(upto, "%Y%m%d").date() - timedelta(days=3))
        keep = [r for r in h.get("rows", []) if f"{start:%Y%m%d}" <= r.get("qd", "") < f"{from_day:%Y%m%d}"]
        rows = keep + _range_tagged(slug, from_day, today)
    else:
        rows = _range_tagged(slug, start, today)
    done = [r for r in rows if r.get("completed") or r.get("qd", "") < f"{today - timedelta(days=2):%Y%m%d}"]
    snap = {"since": f"{start:%Y%m%d}", "upto": f"{today - timedelta(days=1):%Y%m%d}",
            "rows": [r for r in done if r.get("qd", "") < f"{today:%Y%m%d}"]}
    _saved[slug] = snap
    try:
        from app import db
        db.set_setting(f"espn_hist:{slug}", snap)
    except Exception:  # noqa: BLE001
        pass
    return rows


def history(slug: str, days: int = 600) -> pd.DataFrame:
    rows = _history_rows(slug, days)
    now = datetime.now().astimezone()
    out = []
    for r in rows:
        dt = pd.to_datetime(r["date"], utc=True)
        if not r["completed"] or dt > now or r["hg"] in (None, "") or r["ag"] in (None, ""):
            continue
        out.append({"date": dt.tz_convert("America/Bogota").tz_localize(None).normalize(),
                    "home": r["home"], "away": r["away"],
                    "hg": int(r["hg"]), "ag": int(r["ag"])})
    if not out:
        raise RuntimeError("ESPN no devolvio resultados para esta liga")
    df = pd.DataFrame(out).drop_duplicates(["date", "home", "away"]).sort_values("date")
    df["season"] = df["date"].dt.year
    return df.reset_index(drop=True)


META_TTL = 7 * 24 * 3600
SITE = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}"
LOGO_RE = r"^https://a\.espncdn\.com/i/(teamlogos|leaguelogos)/soccer/(500|500-dark)/(\d+)\.png$"


def _logo_path(href: str | None) -> str | None:
    """Convierte la URL de ESPN en la ruta del proxy local /img/..."""
    import re
    m = re.match(LOGO_RE, href or "")
    return f"/img/{m.group(1)}/{m.group(2)}/{m.group(3)}.png" if m else None


def _cached_json(name: str, url: str) -> dict:
    path = CACHE / name
    if path.exists() and time.time() - path.stat().st_mtime < META_TTL:
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        data = requests.get(url, timeout=20).json()
        path.write_text(json.dumps(data), encoding="utf-8")
        return data
    except (requests.RequestException, ValueError):
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _logos(items: list[dict]) -> tuple[str | None, str | None]:
    light = next((l["href"] for l in items if "dark" not in l.get("rel", [])), None)
    dark = next((l["href"] for l in items if "dark" in l.get("rel", [])), None)
    return _logo_path(light), _logo_path(dark or light)


def teams_meta(slug: str) -> list[dict]:
    """Escudo, colores y abreviatura de cada equipo de la liga."""
    data = _cached_json(f"teams_{slug}.json", SITE.format(slug=slug) + "/teams")
    try:
        teams = data["sports"][0]["leagues"][0]["teams"]
    except (KeyError, IndexError):
        return []
    out = []
    for t in teams:
        t = t["team"]
        logo, logo_dark = _logos(t.get("logos", []))
        out.append({"name": t["displayName"], "short": t.get("shortDisplayName") or t["displayName"],
                    "abbr": t.get("abbreviation", ""), "color": "#" + (t.get("color") or "666666"),
                    "alt": "#" + (t.get("alternateColor") or "ffffff"),
                    "logo": logo, "logo_dark": logo_dark})
    return out


def league_meta(slug: str) -> dict:
    data = _cached_json(f"league_{slug}.json", SITE.format(slug=slug) + "/scoreboard")
    try:
        lg = data["leagues"][0]
    except (KeyError, IndexError):
        return {}
    logo, logo_dark = _logos(lg.get("logos", []))
    return {"logo": logo, "logo_dark": logo_dark}


IMG_CACHE = CACHE_DIR / "img"
IMG_CACHE.mkdir(exist_ok=True)


def image(kind: str, variant: str, img_id: str) -> bytes | None:
    """Descarga (una vez) el logo reducido a 128px y lo sirve desde cache."""
    if kind not in ("teamlogos", "leaguelogos") or variant not in ("500", "500-dark") or not img_id.isdigit():
        return None
    path = IMG_CACHE / f"{kind}_{variant}_{img_id}.png"
    if path.exists():
        return path.read_bytes()
    src = f"/i/{kind}/soccer/{variant}/{img_id}.png"
    for url in (f"https://a.espncdn.com/combiner/i?img={src}&w=128&h=128", f"https://a.espncdn.com{src}"):
        try:
            r = requests.get(url, timeout=20)
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
                path.write_bytes(r.content)
                return r.content
        except requests.RequestException:
            continue
    return None


def upcoming(slug: str, days: int = 21) -> list[dict]:
    """Partidos programados y aplazados (sin fecha nueva) de las proximas semanas."""
    today = date.today()
    now = datetime.now().astimezone()
    rows = _range(slug, today - timedelta(days=7), today + timedelta(days=days), workers=8)
    seen, out = set(), []
    for r in sorted(rows, key=lambda r: r["date"]):
        if r["id"] in seen:
            continue
        postponed = "postpon" in (r.get("detail") or "").lower()
        scheduled = r["state"] == "pre" and pd.to_datetime(r["date"], utc=True) >= now
        live = r["state"] == "in"
        if not (scheduled or postponed or live):
            continue
        seen.add(r["id"])
        item = {"id": r["id"], "date": r["date"], "home": r["home"], "away": r["away"], "postponed": postponed}
        if live:
            item.update({"live": True, "hg": r.get("hg"), "ag": r.get("ag"), "clock": r.get("clock")})
        out.append(item)
    return out


# ------------------------------------------------------- centro del partido

STAT_LABELS = [
    ("possessionPct", "Posesión %"), ("totalShots", "Tiros"), ("shotsOnTarget", "Tiros al arco"),
    ("wonCorners", "Córners"), ("saves", "Atajadas"), ("foulsCommitted", "Faltas"),
    ("yellowCards", "Amarillas"), ("redCards", "Rojas"), ("offsides", "Fueras de lugar"),
    ("passPct", "Pases acertados %"),
]


def summary(slug: str, event_id: str) -> dict:
    """Resumen de un partido: estado, alineaciones, estadisticas y eventos."""
    path = CACHE / f"sum_{slug}_{event_id}.json"
    if path.exists():
        cached = json.loads(path.read_text(encoding="utf-8"))
        done = cached.get("status", {}).get("state") == "post"
        if done or time.time() - path.stat().st_mtime < 60:
            return cached
    try:
        j = requests.get(SITE.format(slug=slug) + "/summary", params={"event": event_id}, timeout=20).json()
        data = _parse_summary(j)
    except (requests.RequestException, ValueError, KeyError, IndexError):
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def _parse_summary(j: dict) -> dict:
    comp = j["header"]["competitions"][0]
    st = comp["status"]["type"]
    scores = {c["homeAway"]: c.get("score") for c in comp["competitors"]}
    out = {"status": {"state": st.get("state"), "completed": bool(st.get("completed")),
                      "detail": st.get("description", ""), "clock": st.get("shortDetail", ""),
                      "hg": scores.get("home"), "ag": scores.get("away")},
           "lineups": {}, "stats": [], "events": []}
    for r in j.get("rosters", []) or []:
        side = r.get("homeAway")
        players = r.get("roster") or []
        if not side or not players:
            continue
        def p(x):
            return {"name": x["athlete"].get("displayName"), "num": x.get("jersey"),
                    "pos": (x.get("position") or {}).get("abbreviation", ""),
                    "in": bool(x.get("subbedIn")), "out": bool(x.get("subbedOut"))}
        starters = [p(x) for x in players if x.get("starter")]
        subs = [p(x) for x in players if not x.get("starter")]
        out["lineups"][side] = {"team": r["team"]["displayName"], "formation": r.get("formation"),
                                "starters": starters, "subs": subs}
    teams = (j.get("boxscore") or {}).get("teams") or []
    by_side = {t.get("homeAway"): {s["name"]: s.get("displayValue") for s in t.get("statistics", [])} for t in teams}
    if by_side.get("home") and by_side.get("away"):
        for key, label in STAT_LABELS:
            h, a = by_side["home"].get(key), by_side["away"].get(key)
            if key == "passPct":  # ESPN lo da como fraccion (0.8)
                try:
                    h, a = (f"{round(float(v) * 100)}" if float(v) <= 1 else v for v in (h, a))
                except (TypeError, ValueError):
                    pass
            if h is not None and a is not None:
                out["stats"].append({"key": key, "label": label, "home": h, "away": a})
    home_team = next((c["team"]["displayName"] for c in comp["competitors"] if c["homeAway"] == "home"), "")
    for e in j.get("keyEvents", []) or []:
        typ = (e.get("type") or {}).get("text", "")
        low = typ.lower()
        kind = "gol" if "goal" in low else "amarilla" if "yellow" in low else "roja" if "red card" in low else None
        if not kind:
            continue
        team = (e.get("team") or {}).get("displayName", "")
        who = [a.get("athlete", {}).get("displayName") for a in e.get("participants", []) if a.get("athlete")]
        out["events"].append({"min": (e.get("clock") or {}).get("displayValue", ""), "kind": kind,
                              "side": "home" if team == home_team else "away",
                              "player": who[0] if who else "", "own": "own" in low, "pen": "penalty" in low})
    return out


def find_event(slug: str, home: str, away: str, back_days: int = 2, ahead_days: int = 21) -> dict | None:
    """Busca el partido (nombres ESPN) cerca de hoy: primero en vivo/por jugar, luego el mas reciente."""
    today = date.today()
    rows = _range(slug, today - timedelta(days=back_days), today + timedelta(days=ahead_days), workers=8)
    hits = [r for r in rows if r["home"] == home and r["away"] == away]
    live = [r for r in hits if r["state"] == "in"]
    if live:
        return live[0]
    coming = sorted([r for r in hits if r["state"] == "pre"], key=lambda r: r["date"])
    if coming:
        return coming[0]
    done = sorted([r for r in hits if r["state"] == "post"], key=lambda r: r["date"], reverse=True)
    return done[0] if done else None


def habitual_xi(slug: str, team: str, n_matches: int = 5) -> dict:
    """Titulares habituales: jugadores que fueron titulares en al menos 3 de los ultimos 5 partidos."""
    today = date.today()
    rows = _range(slug, today - timedelta(days=75), today, workers=8)
    played = [r for r in rows if r.get("completed") and team in (r["home"], r["away"])]
    played = sorted({r["id"]: r for r in played}.values(), key=lambda r: r["date"])[-n_matches:]
    counts: dict[str, int] = {}
    pos: dict[str, str] = {}
    for r in played:
        s = summary(slug, r["id"])
        side = "home" if r["home"] == team else "away"
        for p in (s.get("lineups", {}).get(side) or {}).get("starters", []):
            counts[p["name"]] = counts.get(p["name"], 0) + 1
            pos[p["name"]] = p["pos"]
    need = max(2, round(len(played) * 0.6))  # 3 de 5
    regulars = sorted([k for k, c in counts.items() if c >= need], key=lambda k: -counts[k])
    return {"matches": len(played), "players": [{"name": k, "pos": pos.get(k, ""), "starts": counts[k]} for k in regulars]}
