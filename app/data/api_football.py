"""Cliente de API-Football (api-sports.io).

Plan gratis: 100 peticiones/dia. Todas las respuestas se guardan en cache
para no gastar el cupo. Se usa para Liga BetPlay, proximos partidos,
lesiones, goleadores y estadisticas por equipo/jugador.
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import date

import pandas as pd
import requests

from app.config import API_FOOTBALL_KEY, CACHE_DIR

BASE = "https://v3.football.api-sports.io"


class ApiFootballError(RuntimeError):
    pass


def enabled() -> bool:
    return bool(API_FOOTBALL_KEY)


def _get(endpoint: str, params: dict, ttl: int = 6 * 3600) -> list:
    if not enabled():
        raise ApiFootballError("Falta API_FOOTBALL_KEY en el archivo .env")
    key = hashlib.md5(f"{endpoint}{sorted(params.items())}".encode()).hexdigest()
    path = CACHE_DIR / f"af_{key}.json"
    if path.exists() and time.time() - path.stat().st_mtime < ttl:
        return json.loads(path.read_text(encoding="utf-8"))
    r = requests.get(f"{BASE}/{endpoint}", params=params,
                     headers={"x-apisports-key": API_FOOTBALL_KEY}, timeout=20)
    r.raise_for_status()
    body = r.json()
    errors = body.get("errors")
    if errors:
        raise ApiFootballError(f"API-Football: {errors}")
    data = body.get("response", [])
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


def default_season(league_id: int) -> int:
    # Ligas sudamericanas usan ano calendario; europeas el ano de inicio.
    today = date.today()
    return today.year


def results(league_id: int, season: int) -> pd.DataFrame:
    """Partidos terminados en formato normalizado (date, home, away, hg, ag)."""
    data = _get("fixtures", {"league": league_id, "season": season, "status": "FT-AET-PEN"})
    rows = []
    for f in data:
        g = f["goals"]
        if g["home"] is None or g["away"] is None:
            continue
        rows.append({
            "date": pd.to_datetime(f["fixture"]["date"]).tz_localize(None),
            "home": f["teams"]["home"]["name"],
            "away": f["teams"]["away"]["name"],
            "hg": int(g["home"]), "ag": int(g["away"]),
            "season": season,
        })
    return pd.DataFrame(rows)


def load_league(league_id: int, seasons: int = 2) -> pd.DataFrame:
    season = default_season(league_id)
    frames = []
    for s in range(season - seasons + 1, season + 1):
        try:
            df = results(league_id, s)
            if len(df):
                frames.append(df)
        except ApiFootballError:
            if s == season and not frames:
                raise
    if not frames:
        raise ApiFootballError("Sin resultados para esa liga/temporada (revisa tu plan de API-Football)")
    return pd.concat(frames, ignore_index=True).sort_values("date").reset_index(drop=True)


def upcoming(league_id: int, season: int | None = None, n: int = 15) -> list[dict]:
    season = season or default_season(league_id)
    data = _get("fixtures", {"league": league_id, "season": season, "status": "NS"}, ttl=3 * 3600)
    data = sorted(data, key=lambda f: f["fixture"]["timestamp"])[:n]
    return [{
        "fixture_id": f["fixture"]["id"],
        "date": f["fixture"]["date"],
        "home": f["teams"]["home"]["name"], "home_id": f["teams"]["home"]["id"],
        "away": f["teams"]["away"]["name"], "away_id": f["teams"]["away"]["id"],
        "round": f["league"].get("round"),
    } for f in data]


def injuries(fixture_id: int) -> list[dict]:
    data = _get("injuries", {"fixture": fixture_id}, ttl=3 * 3600)
    return [{
        "team": i["team"]["name"], "player": i["player"]["name"],
        "type": i["player"].get("type"), "reason": i["player"].get("reason"),
    } for i in data]


def top_scorers(league_id: int, season: int | None = None) -> list[dict]:
    season = season or default_season(league_id)
    data = _get("players/topscorers", {"league": league_id, "season": season}, ttl=24 * 3600)
    out = []
    for p in data[:15]:
        st = p["statistics"][0]
        out.append({
            "player": p["player"]["name"], "team": st["team"]["name"],
            "goals": st["goals"]["total"], "assists": st["goals"]["assists"],
            "apps": st["games"]["appearences"], "rating": st["games"]["rating"],
        })
    return out


def team_players(team_id: int, season: int) -> list[dict]:
    """Rendimiento por jugador de un equipo (goles, asistencias, minutos, rating)."""
    data = _get("players", {"team": team_id, "season": season}, ttl=24 * 3600)
    out = []
    for p in data:
        st = p["statistics"][0]
        mins = st["games"]["minutes"] or 0
        if mins < 90:
            continue
        out.append({
            "player": p["player"]["name"], "pos": st["games"]["position"],
            "minutes": mins, "goals": st["goals"]["total"] or 0,
            "assists": st["goals"]["assists"] or 0,
            "rating": st["games"]["rating"],
        })
    return sorted(out, key=lambda x: -x["minutes"])[:18]
