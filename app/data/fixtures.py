"""Partidos de la semana con cuotas de ~8 casas (football-data.co.uk/fixtures.csv).

Sirve para elegir partido sin escribir equipos y para comparar la cuota de
BetPlay con el consenso del mercado (promedio) y la mejor cuota disponible.
"""
from __future__ import annotations

import io
import time

import pandas as pd
import requests

from app.config import CACHE_DIR

URL = "https://www.football-data.co.uk/fixtures.csv"
PATH = CACHE_DIR / "fixtures.csv"
TTL = 3 * 3600

AVG = {"1": "AvgH", "X": "AvgD", "2": "AvgA", "OVER_2.5": "Avg>2.5", "UNDER_2.5": "Avg<2.5"}
MAX = {"1": "MaxH", "X": "MaxD", "2": "MaxA", "OVER_2.5": "Max>2.5", "UNDER_2.5": "Max<2.5"}


def _load() -> pd.DataFrame:
    if not PATH.exists() or time.time() - PATH.stat().st_mtime > TTL:
        try:
            r = requests.get(URL, timeout=20)
            if r.status_code == 200 and len(r.content) > 200:
                PATH.write_bytes(r.content)
        except requests.RequestException:
            pass
    if not PATH.exists():
        return pd.DataFrame()
    raw = PATH.read_bytes()
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return pd.read_csv(io.BytesIO(raw), encoding=enc, on_bad_lines="skip")
        except UnicodeDecodeError:
            continue
    return pd.DataFrame()


def _odds(row, cols: dict) -> dict:
    out = {}
    for k, c in cols.items():
        if c in row and pd.notna(row[c]):
            out[k] = float(row[c])
    return out


NEW_URL = "https://www.football-data.co.uk/new_league_fixtures.csv"
NEW_PATH = CACHE_DIR / "new_fixtures.csv"


def upcoming_extra(country: str) -> list[dict]:
    """Partidos con cuotas de las ligas extra (Argentina, Brasil, Mexico, MLS...)."""
    if not NEW_PATH.exists() or time.time() - NEW_PATH.stat().st_mtime > TTL:
        try:
            r = requests.get(NEW_URL, timeout=20)
            if r.status_code == 200 and len(r.content) > 200:
                NEW_PATH.write_bytes(r.content)
        except requests.RequestException:
            pass
    if not NEW_PATH.exists():
        return []
    df = pd.read_csv(NEW_PATH, encoding="utf-8-sig", on_bad_lines="skip")
    df = df[df["Country"] == country]
    out = []
    for _, r in df.iterrows():
        out.append({"home": str(r["Home"]).strip(), "away": str(r["Away"]).strip(),
                    "consensus": _odds(r, {"1": "AvgH", "X": "AvgD", "2": "AvgA"}),
                    "best": _odds(r, {"1": "MaxH", "X": "MaxD", "2": "MaxA"})})
    return out


def upcoming(league_code: str) -> list[dict]:
    df = _load()
    if df.empty or "Div" not in df.columns:
        return []
    df = df[df["Div"] == league_code].copy()
    df["dt"] = pd.to_datetime(df["Date"] + " " + df.get("Time", "00:00").fillna("00:00"),
                              dayfirst=True, errors="coerce")
    today = pd.Timestamp.now().normalize()
    df = df[df["dt"] >= today].sort_values("dt")
    return [{
        "date": r["dt"].isoformat(),
        "home": str(r["HomeTeam"]).strip(),
        "away": str(r["AwayTeam"]).strip(),
        "consensus": _odds(r, AVG),
        "best": _odds(r, MAX),
    } for _, r in df.iterrows()]
