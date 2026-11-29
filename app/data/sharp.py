"""Cuota de referencia "afilada": Pinnacle, vía The Odds API (plan gratis, 500 créditos/mes).

Por qué: en el backtest (8.148 partidos, 2022-2025) nuestro modelo perdía -10% frente al mercado,
mientras que apostar solo cuando una casa pagaba más que la cuota JUSTA de Pinnacle (sin margen)
le ganó a la cuota de cierre en todos los casos. Pinnacle es la referencia de probabilidad.

Ahorro de créditos: 1 crédito por liga por consulta (mercado h2h, solo Pinnacle). Se consulta
solo cuando alguien mira esa liga y se guarda en la base de datos unas horas.
"""
from __future__ import annotations

import difflib
import os
import threading
import time
from datetime import datetime, timezone

import requests

from app import db
from app.data.names import norm

URL = "https://api.the-odds-api.com/v4/sports/{sport}/odds"
SPORTS = {
    "fd:E0": "soccer_epl", "fd:E1": "soccer_efl_champ", "fd:SP1": "soccer_spain_la_liga",
    "fd:I1": "soccer_italy_serie_a", "fd:D1": "soccer_germany_bundesliga", "fd:F1": "soccer_france_ligue_one",
    "fd:N1": "soccer_netherlands_eredivisie", "fd:P1": "soccer_portugal_primeira_liga",
    "fx:ARG": "soccer_argentina_primera_division", "fx:BRA": "soccer_brazil_campeonato",
    "fx:MEX": "soccer_mexico_ligamx", "fx:USA": "soccer_usa_mls",
}
_locks: dict[str, threading.Lock] = {}


def _key() -> str:
    return os.getenv("ODDS_API_KEY", "").strip()


def enabled() -> bool:
    return bool(_key())


def supported(league_key: str) -> bool:
    return league_key in SPORTS


def _ttl() -> float:
    """Horas de caché: más largas si quedan pocos créditos en el mes."""
    base = float(os.getenv("SHARP_TTL_HOURS", "6"))
    q = db.get_setting("sharp_quota") or {}
    left = q.get("remaining")
    if left is not None and left < 100:
        return base * 4
    return base


def fair(prices: dict[str, float]) -> dict[str, float]:
    inv = {k: 1 / v for k, v in prices.items() if v and v > 1}
    tot = sum(inv.values())
    return {k: round(x / tot, 4) for k, x in inv.items()} if len(inv) == 3 else {}


def _parse(events: list[dict]) -> list[dict]:
    out = []
    for ev in events:
        bm = next((b for b in ev.get("bookmakers") or [] if b.get("key") == "pinnacle"), None)
        mk = next((m for m in (bm or {}).get("markets") or [] if m.get("key") == "h2h"), None)
        if not mk:
            continue
        prices = {}
        for o in mk.get("outcomes") or []:
            name = o.get("name")
            k = "1" if name == ev["home_team"] else "2" if name == ev["away_team"] else "X" if str(name).lower() in ("draw", "empate", "tie") else None
            if k:
                prices[k] = float(o["price"])
        f = fair(prices)
        if f:
            out.append({"home": ev["home_team"], "away": ev["away_team"], "start": ev.get("commence_time"),
                        "odds": prices, "fair": f, "updated": bm.get("last_update") or mk.get("last_update")})
    return out


def league_odds(league_key: str) -> list[dict]:
    """Partidos de la liga con la cuota de Pinnacle y su probabilidad justa (sin margen)."""
    if not enabled() or league_key not in SPORTS:
        return []
    ck = f"sharp:{league_key}"
    hit = db.get_setting(ck)
    if hit and time.time() - hit.get("t", 0) < _ttl() * 3600:
        return hit["events"]
    lock = _locks.setdefault(league_key, threading.Lock())
    with lock:
        hit = db.get_setting(ck)
        if hit and time.time() - hit.get("t", 0) < _ttl() * 3600:
            return hit["events"]
        q = db.get_setting("sharp_quota") or {}
        if q.get("remaining") is not None and q["remaining"] < 5 and time.time() - q.get("t", 0) < 86400:
            return (hit or {}).get("events", [])  # sin créditos: usar lo último que haya
        try:
            r = requests.get(URL.format(sport=SPORTS[league_key]), timeout=20, params={
                "apiKey": _key(), "markets": "h2h", "bookmakers": "pinnacle", "oddsFormat": "decimal"})
        except requests.RequestException:
            return (hit or {}).get("events", [])
        rem = r.headers.get("x-requests-remaining")
        if rem is not None:
            try:
                db.set_setting("sharp_quota", {"remaining": int(float(rem)), "used": int(float(r.headers.get("x-requests-used", 0))),
                                               "t": time.time()})
            except ValueError:
                pass
        if r.status_code != 200:
            return (hit or {}).get("events", [])
        events = _parse(r.json())
        db.set_setting(ck, {"t": time.time(), "events": events})
        return events


def _sim(a: str, b: str) -> float:
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if (a in b or b in a) and min(len(a), len(b)) >= 4:
        return 0.9
    return difflib.SequenceMatcher(None, a, b).ratio()


def for_match(league_key: str, home_names: list[str], away_names: list[str],
              kickoff: str | None = None) -> dict | None:
    """Busca el partido en Pinnacle comparando nombres (y fecha si la hay)."""
    events = league_odds(league_key)
    best, score = None, 0.0
    for ev in events:
        sh = max(_sim(ev["home"], n) for n in home_names if n)
        sa = max(_sim(ev["away"], n) for n in away_names if n)
        s = min(sh, sa)
        if kickoff and ev.get("start"):
            try:
                d1 = datetime.fromisoformat(str(kickoff).replace("Z", "+00:00"))
                d2 = datetime.fromisoformat(ev["start"].replace("Z", "+00:00"))
                if d1.tzinfo is None:
                    d1 = d1.replace(tzinfo=timezone.utc)
                if abs((d1 - d2).total_seconds()) > 3 * 86400:
                    continue
            except ValueError:
                pass
        if s > score:
            best, score = ev, s
    return best if best and score >= 0.72 else None


def quota() -> dict:
    return db.get_setting("sharp_quota") or {}
