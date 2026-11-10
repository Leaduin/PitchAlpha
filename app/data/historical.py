"""Historico gratis de resultados + cuotas desde football-data.co.uk.

Formato normalizado de salida (DataFrame):
    date, home, away, hg, ag, odds_h, odds_d, odds_a, odds_o25, odds_u25
"""
from __future__ import annotations

import io
import time
from datetime import date

import pandas as pd
import requests

from app.config import CACHE_DIR

BASE = "https://www.football-data.co.uk/mmz4281/{season}/{league}.csv"

# Preferencia de columnas de cuotas: promedio del mercado > Bet365 > Pinnacle
ODDS_COLS = {
    "odds_h": ["AvgH", "B365H", "PSH", "BbAvH"],
    "odds_d": ["AvgD", "B365D", "PSD", "BbAvD"],
    "odds_a": ["AvgA", "B365A", "PSA", "BbAvA"],
    "odds_o25": ["Avg>2.5", "B365>2.5", "P>2.5", "BbAv>2.5"],
    "odds_u25": ["Avg<2.5", "B365<2.5", "P<2.5", "BbAv<2.5"],
}


def season_code(start_year: int) -> str:
    return f"{start_year % 100:02d}{(start_year + 1) % 100:02d}"


def current_season_start(today: date | None = None) -> int:
    today = today or date.today()
    return today.year if today.month >= 7 else today.year - 1


def _download(league: str, start_year: int) -> pd.DataFrame | None:
    code = season_code(start_year)
    path = CACHE_DIR / f"fd_{league}_{code}.csv"
    is_current = start_year == current_season_start()
    fresh = path.exists() and (not is_current or time.time() - path.stat().st_mtime < 6 * 3600)
    if not fresh:
        try:
            r = requests.get(BASE.format(season=code, league=league), timeout=20)
            if r.status_code != 200 or len(r.content) < 200:
                return pd.read_csv(path, encoding="latin-1") if path.exists() else None
            path.write_bytes(r.content)
        except requests.RequestException:
            if not path.exists():
                return None
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return pd.read_csv(io.BytesIO(raw), encoding=enc, on_bad_lines="skip")
        except UnicodeDecodeError:
            continue
    return None


def _normalize(df: pd.DataFrame) -> pd.DataFrame:
    df = df.dropna(subset=["HomeTeam", "AwayTeam", "FTHG", "FTAG"]).copy()
    out = pd.DataFrame({
        "date": pd.to_datetime(df["Date"], dayfirst=True, errors="coerce"),
        "home": df["HomeTeam"].astype(str).str.strip(),
        "away": df["AwayTeam"].astype(str).str.strip(),
        "hg": df["FTHG"].astype(int),
        "ag": df["FTAG"].astype(int),
    })
    for name, candidates in ODDS_COLS.items():
        col = next((c for c in candidates if c in df.columns and df[c].notna().any()), None)
        out[name] = pd.to_numeric(df[col], errors="coerce") if col else float("nan")
    # Tiros totales y al arco: base del xG aproximado
    for name, col in (("hs", "HS"), ("as_", "AS"), ("hst", "HST"), ("ast", "AST")):
        out[name] = pd.to_numeric(df[col], errors="coerce") if col in df.columns else float("nan")
    return out.dropna(subset=["date"])


EXTRA_URL = "https://www.football-data.co.uk/new/{code}.csv"


def load_extra(code: str, years: int = 3) -> pd.DataFrame:
    """Ligas extra (Argentina, Brasil, Mexico, MLS...): un archivo con todas las temporadas."""
    path = CACHE_DIR / f"fdx_{code}.csv"
    if not path.exists() or time.time() - path.stat().st_mtime > 6 * 3600:
        try:
            r = requests.get(EXTRA_URL.format(code=code), timeout=30)
            if r.status_code == 200 and len(r.content) > 200:
                path.write_bytes(r.content)
        except requests.RequestException:
            pass
    if not path.exists():
        raise RuntimeError(f"No se pudo descargar la liga {code}")
    df = pd.read_csv(path, encoding="utf-8-sig", on_bad_lines="skip").dropna(subset=["Home", "Away", "HG", "AG"])
    out = pd.DataFrame({
        "date": pd.to_datetime(df["Date"], dayfirst=True, errors="coerce"),
        "home": df["Home"].astype(str).str.strip(), "away": df["Away"].astype(str).str.strip(),
        "hg": df["HG"].astype(int), "ag": df["AG"].astype(int),
        "season": df["Season"].astype(str).str[:4].astype(int),
    })
    for name, col in (("odds_h", "AvgCH"), ("odds_d", "AvgCD"), ("odds_a", "AvgCA")):
        out[name] = pd.to_numeric(df[col], errors="coerce") if col in df.columns else float("nan")
    out = out.dropna(subset=["date"])
    out = out[out["date"] >= pd.Timestamp.now() - pd.Timedelta(days=365 * years)]
    return out.sort_values("date").reset_index(drop=True)


def load_league(league: str, seasons: int = 3) -> pd.DataFrame:
    """Carga las ultimas `seasons` temporadas (incluida la actual) de una liga."""
    start = current_season_start()
    frames = []
    for y in range(start - seasons + 1, start + 1):
        raw = _download(league, y)
        if raw is not None and len(raw):
            n = _normalize(raw)
            n["season"] = y
            frames.append(n)
    if not frames:
        raise RuntimeError(f"No se pudo descargar historico para la liga {league}")
    return pd.concat(frames, ignore_index=True).sort_values("date").reset_index(drop=True)
