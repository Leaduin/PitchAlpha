"""Base de datos SQLite: apuestas, predicciones reales y ajustes aprendidos."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from app.config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS bets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    match TEXT NOT NULL,
    market TEXT NOT NULL,
    odds REAL NOT NULL,
    stake REAL NOT NULL,
    model_prob REAL,
    edge REAL,
    status TEXT NOT NULL DEFAULT 'pendiente',
    profit REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    league TEXT NOT NULL,
    home TEXT NOT NULL,
    away TEXT NOT NULL,
    home_name TEXT,
    away_name TEXT,
    kickoff TEXT,
    probs TEXT NOT NULL,        -- probabilidades finales por mercado (JSON)
    model_probs TEXT NOT NULL,  -- solo estadisticas (JSON)
    odds TEXT NOT NULL,         -- cuotas de BetPlay ingresadas (JSON)
    verdict_market TEXT,
    verdict_odds REAL,
    status TEXT NOT NULL DEFAULT 'pendiente',
    hg INTEGER,
    ag INTEGER,
    settled_at TEXT
);
CREATE TABLE IF NOT EXISTS betplay_odds (
    league TEXT NOT NULL,
    home TEXT NOT NULL,
    away TEXT NOT NULL,
    odds TEXT NOT NULL,       -- ultimas cuotas vistas en BetPlay por la extension (JSON)
    start TEXT,
    seen_at TEXT NOT NULL,
    PRIMARY KEY (league, home, away)
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""
_migrated = False


@contextmanager
def conn():
    global _migrated
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    if not _migrated:
        c.executescript(SCHEMA)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(bets)")}
        for col, typ in (("market_code", "TEXT"), ("prediction_id", "INTEGER"), ("auto", "INTEGER DEFAULT 0")):
            if col not in cols:
                c.execute(f"ALTER TABLE bets ADD COLUMN {col} {typ}")
        _migrated = True
    try:
        yield c
        c.commit()
    finally:
        c.close()


def _now() -> str:
    return datetime.now().isoformat(timespec="minutes")


# ---------------------------------------------------------------- apuestas

def add_bet(match: str, market: str, odds: float, stake: float, model_prob: float | None,
            edge: float | None, market_code: str | None = None, prediction_id: int | None = None) -> int:
    with conn() as c:
        cur = c.execute(
            "INSERT INTO bets (created_at, match, market, odds, stake, model_prob, edge, market_code, prediction_id)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (_now(), match, market, odds, stake, model_prob, edge, market_code, prediction_id))
        return cur.lastrowid


def settle(bet_id: int, status: str, auto: bool = False) -> None:
    if status not in ("ganada", "perdida", "nula"):
        raise ValueError("status debe ser ganada, perdida o nula")
    with conn() as c:
        row = c.execute("SELECT odds, stake FROM bets WHERE id=?", (bet_id,)).fetchone()
        if not row:
            raise KeyError(bet_id)
        profit = {"ganada": row["stake"] * (row["odds"] - 1), "perdida": -row["stake"], "nula": 0}[status]
        c.execute("UPDATE bets SET status=?, profit=?, auto=? WHERE id=?",
                  (status, round(profit, 2), int(auto), bet_id))


def delete(bet_id: int) -> None:
    with conn() as c:
        c.execute("DELETE FROM bets WHERE id=?", (bet_id,))


def list_bets() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM bets ORDER BY id DESC")]


def pending_bets_for(prediction_id: int) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM bets WHERE prediction_id=? AND status='pendiente'", (prediction_id,))]


def stats() -> dict:
    bets = list_bets()
    settled = [b for b in bets if b["status"] in ("ganada", "perdida")]
    staked = sum(b["stake"] for b in settled)
    profit = sum(b["profit"] for b in settled)
    return {
        "total": len(bets),
        "pending": sum(b["status"] == "pendiente" for b in bets),
        "settled": len(settled),
        "won": sum(b["status"] == "ganada" for b in settled),
        "staked": round(staked, 0),
        "profit": round(profit, 0),
        "roi": round(profit / staked, 4) if staked else 0,
        "avg_edge": round(sum(b["edge"] or 0 for b in settled) / len(settled), 4) if settled else 0,
    }


# ------------------------------------------------------------ predicciones

def save_prediction(league: str, home: str, away: str, home_name: str, away_name: str,
                    kickoff: str | None, probs: dict, model_probs: dict, odds: dict,
                    verdict_market: str | None, verdict_odds: float | None) -> int:
    """Guarda (o actualiza, si sigue pendiente) la prediccion de un partido."""
    with conn() as c:
        row = c.execute("SELECT id, kickoff FROM predictions WHERE league=? AND home=? AND away=? AND status='pendiente'",
                        (league, home, away)).fetchone()
        data = (json.dumps(probs), json.dumps(model_probs), json.dumps(odds), verdict_market, verdict_odds)
        if row:
            c.execute("UPDATE predictions SET updated_at=?, probs=?, model_probs=?, odds=?, verdict_market=?,"
                      " verdict_odds=?, kickoff=COALESCE(?, kickoff), home_name=?, away_name=? WHERE id=?",
                      (_now(), *data, kickoff, home_name, away_name, row["id"]))
            return row["id"]
        cur = c.execute(
            "INSERT INTO predictions (created_at, updated_at, league, home, away, home_name, away_name, kickoff,"
            " probs, model_probs, odds, verdict_market, verdict_odds) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (_now(), _now(), league, home, away, home_name, away_name, kickoff, *data))
        return cur.lastrowid


def _pred(r) -> dict:
    d = dict(r)
    for k in ("probs", "model_probs", "odds"):
        d[k] = json.loads(d[k] or "{}")
    return d


def pending_predictions() -> list[dict]:
    with conn() as c:
        return [_pred(r) for r in c.execute("SELECT * FROM predictions WHERE status='pendiente'")]


def finished_predictions() -> list[dict]:
    with conn() as c:
        return [_pred(r) for r in c.execute("SELECT * FROM predictions WHERE status='terminado' ORDER BY settled_at DESC")]


def list_predictions(limit: int = 60) -> list[dict]:
    with conn() as c:
        return [_pred(r) for r in c.execute(
            "SELECT * FROM predictions ORDER BY CASE status WHEN 'pendiente' THEN 0 ELSE 1 END,"
            " COALESCE(settled_at, updated_at) DESC LIMIT ?", (limit,))]


def finish_prediction(pred_id: int, hg: int, ag: int) -> None:
    with conn() as c:
        c.execute("UPDATE predictions SET status='terminado', hg=?, ag=?, settled_at=? WHERE id=?",
                  (hg, ag, _now(), pred_id))


def delete_prediction(pred_id: int) -> None:
    with conn() as c:
        c.execute("DELETE FROM predictions WHERE id=?", (pred_id,))


# ------------------------------------------- cuotas de BetPlay (extension)

def save_bp_odds(league: str, home: str, away: str, odds: dict, start: str | None = None) -> None:
    """Guarda las cuotas que la extension vio en BetPlay. Si las anteriores son de hoy,
    combina mercados (la lista solo trae 1X2; la pagina del partido trae todos)."""
    if not odds:
        return
    with conn() as c:
        row = c.execute("SELECT odds, start, seen_at FROM betplay_odds WHERE league=? AND home=? AND away=?",
                        (league, home, away)).fetchone()
        merged = dict(odds)
        if row and row["seen_at"][:10] == _now()[:10]:
            merged = {**json.loads(row["odds"]), **odds}
        c.execute("INSERT INTO betplay_odds (league, home, away, odds, start, seen_at) VALUES (?,?,?,?,?,?) "
                  "ON CONFLICT(league, home, away) DO UPDATE SET odds=excluded.odds, "
                  "start=COALESCE(excluded.start, betplay_odds.start), seen_at=excluded.seen_at",
                  (league, home, away, json.dumps(merged), start or (row["start"] if row else None),
                   datetime.now().isoformat(timespec="seconds")))


def get_bp_odds(league: str, home: str | None = None, away: str | None = None) -> list[dict]:
    with conn() as c:
        if home and away:
            rows = c.execute("SELECT * FROM betplay_odds WHERE league=? AND home=? AND away=?", (league, home, away))
        else:
            rows = c.execute("SELECT * FROM betplay_odds WHERE league=?", (league,))
        out = []
        for r in rows:
            d = dict(r)
            d["odds"] = json.loads(d["odds"])
            d["age_min"] = round((datetime.now() - datetime.fromisoformat(d["seen_at"])).total_seconds() / 60, 1)
            out.append(d)
        return out


# ----------------------------------------------------------------- ajustes

def get_setting(key: str, default=None):
    with conn() as c:
        r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r["value"]) if r else default


def set_setting(key: str, value) -> None:
    with conn() as c:
        c.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value)))
