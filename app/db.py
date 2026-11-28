"""Base de datos: apuestas, predicciones reales, cuotas vistas en BetPlay y ajustes.

Dos motores con el mismo codigo:
  - SQLite (`data.db`)  -> modo local, sin cuentas. DATABASE_URL vacio.
  - Postgres (Supabase) -> app publicada, datos por usuario. DATABASE_URL="postgresql://..."

`user_id` NULL = modo local / anonimo. Con cuenta, cada fila lleva el id de Google (Supabase).
Las cuotas de BetPlay y la calibracion del modelo son compartidas (no son datos personales).
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

from app import config

SCHEMA_SQLITE = """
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
    profit REAL NOT NULL DEFAULT 0,
    market_code TEXT,
    prediction_id INTEGER,
    auto INTEGER DEFAULT 0,
    user_id TEXT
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
    probs TEXT NOT NULL,
    model_probs TEXT NOT NULL,
    odds TEXT NOT NULL,
    verdict_market TEXT,
    verdict_odds REAL,
    status TEXT NOT NULL DEFAULT 'pendiente',
    hg INTEGER,
    ag INTEGER,
    settled_at TEXT,
    user_id TEXT
);
CREATE TABLE IF NOT EXISTS betplay_odds (
    league TEXT NOT NULL,
    home TEXT NOT NULL,
    away TEXT NOT NULL,
    odds TEXT NOT NULL,
    start TEXT,
    seen_at TEXT NOT NULL,
    PRIMARY KEY (league, home, away)
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS user_settings (
    user_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (user_id, key)
);
"""
SCHEMA_PG = (SCHEMA_SQLITE
             .replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
             .replace("REAL", "DOUBLE PRECISION"))
# Columnas agregadas despues de la primera version (para bases ya existentes)
MIGRATIONS = {
    "bets": (("market_code", "TEXT"), ("prediction_id", "INTEGER"), ("auto", "INTEGER DEFAULT 0"), ("user_id", "TEXT")),
    "predictions": (("user_id", "TEXT"),),
}
INDEXES = (
    "CREATE INDEX IF NOT EXISTS ix_bets_user ON bets (user_id, id)",
    "CREATE INDEX IF NOT EXISTS ix_pred_user_status ON predictions (user_id, status)",
    "CREATE INDEX IF NOT EXISTS ix_pred_status ON predictions (status)",
)

_migrated = False
_mig_lock = threading.Lock()


def is_postgres() -> bool:
    return config.DATABASE_URL.startswith(("postgres://", "postgresql://"))


class _Conn:
    """Envoltura minima para que el mismo SQL (con `?`) corra en SQLite y Postgres."""

    def __init__(self, raw, pg: bool):
        self.raw, self.pg = raw, pg

    def execute(self, sql: str, params=()):
        if self.pg:
            return self.raw.execute(sql.replace("?", "%s"), params)
        return self.raw.execute(sql, params)

    def insert(self, sql: str, params=()) -> int:
        """INSERT que devuelve el id nuevo en ambos motores."""
        if self.pg:
            return self.raw.execute(sql.replace("?", "%s") + " RETURNING id", params).fetchone()["id"]
        return self.raw.execute(sql, params).lastrowid

    def commit(self):
        self.raw.commit()

    def close(self):
        self.raw.close()


def _migrate(c: _Conn) -> None:
    if c.pg:
        for stmt in SCHEMA_PG.split(";"):
            if stmt.strip():
                c.execute(stmt)
        for table, cols in MIGRATIONS.items():
            for col, typ in cols:
                c.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {typ.replace('REAL', 'DOUBLE PRECISION')}")
    else:
        c.raw.executescript(SCHEMA_SQLITE)
        for table, cols in MIGRATIONS.items():
            have = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
            for col, typ in cols:
                if col not in have:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    for ix in INDEXES:
        c.execute(ix)


def _open() -> _Conn:
    if is_postgres():
        import psycopg
        from psycopg.rows import dict_row
        return _Conn(psycopg.connect(config.DATABASE_URL, row_factory=dict_row, connect_timeout=10), pg=True)
    raw = sqlite3.connect(config.DB_PATH, timeout=10)
    raw.row_factory = sqlite3.Row
    return _Conn(raw, pg=False)


@contextmanager
def conn():
    global _migrated
    c = _open()
    try:
        if not _migrated:
            with _mig_lock:
                if not _migrated:
                    _migrate(c)
                    c.commit()
                    _migrated = True
        yield c
        c.commit()
    finally:
        c.close()


def reset_for_tests() -> None:
    """Obliga a re-crear el esquema (p. ej. con otra DB_PATH en pruebas)."""
    global _migrated
    _migrated = False


def _now() -> str:
    return datetime.now().isoformat(timespec="minutes")


def _user_clause(user_id: str | None, prefix: str = "AND") -> tuple[str, tuple]:
    """Filtro por usuario: NULL en modo local, el id con cuenta."""
    if user_id is None:
        return f" {prefix} user_id IS NULL", ()
    return f" {prefix} user_id=?", (user_id,)


# ---------------------------------------------------------------- apuestas

def add_bet(match: str, market: str, odds: float, stake: float, model_prob: float | None,
            edge: float | None, market_code: str | None = None, prediction_id: int | None = None,
            user_id: str | None = None) -> int:
    with conn() as c:
        return c.insert(
            "INSERT INTO bets (created_at, match, market, odds, stake, model_prob, edge, market_code, prediction_id, user_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (_now(), match, market, odds, stake, model_prob, edge, market_code, prediction_id, user_id))


def settle(bet_id: int, status: str, auto: bool = False, user_id: str | None = None, any_user: bool = False) -> None:
    """Marca una apuesta. `any_user=True` lo usa la liquidacion automatica (sin dueño)."""
    if status not in ("ganada", "perdida", "nula"):
        raise ValueError("status debe ser ganada, perdida o nula")
    with conn() as c:
        where, params = ("", ()) if any_user else _user_clause(user_id)
        row = c.execute(f"SELECT odds, stake FROM bets WHERE id=?{where}", (bet_id, *params)).fetchone()
        if not row:
            raise KeyError(bet_id)
        profit = {"ganada": row["stake"] * (row["odds"] - 1), "perdida": -row["stake"], "nula": 0}[status]
        c.execute("UPDATE bets SET status=?, profit=?, auto=? WHERE id=?",
                  (status, round(profit, 2), int(auto), bet_id))


def delete(bet_id: int, user_id: str | None = None) -> None:
    with conn() as c:
        where, params = _user_clause(user_id)
        c.execute(f"DELETE FROM bets WHERE id=?{where}", (bet_id, *params))


def list_bets(user_id: str | None = None) -> list[dict]:
    with conn() as c:
        where, params = _user_clause(user_id, "WHERE")
        return [dict(r) for r in c.execute(f"SELECT * FROM bets{where} ORDER BY id DESC", params)]


def all_bets() -> list[dict]:
    """Apuestas de todos (liquidación automática y avisos del bot a cada persona)."""
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM bets ORDER BY id DESC")]


def pending_bets_for(prediction_id: int) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM bets WHERE prediction_id=? AND status='pendiente'", (prediction_id,))]


def stats(user_id: str | None = None) -> dict:
    bets = list_bets(user_id)
    settled = [b for b in bets if b["status"] in ("ganada", "perdida")]
    staked = sum(b["stake"] for b in settled)
    profit = sum(b["profit"] for b in settled)
    month = datetime.now().strftime("%Y-%m")
    this_month = [b for b in settled if str(b["created_at"]).startswith(month)]
    return {
        "total": len(bets),
        "pending": sum(b["status"] == "pendiente" for b in bets),
        "settled": len(settled),
        "won": sum(b["status"] == "ganada" for b in settled),
        "staked": round(staked, 0),
        "profit": round(profit, 0),
        "roi": round(profit / staked, 4) if staked else 0,
        "avg_edge": round(sum(b["edge"] or 0 for b in settled) / len(settled), 4) if settled else 0,
        "month_profit": round(sum(b["profit"] for b in this_month), 0),
        "month_staked": round(sum(b["stake"] for b in this_month), 0),
        "month_settled": len(this_month),
    }


# ------------------------------------------------------------ predicciones

def save_prediction(league: str, home: str, away: str, home_name: str, away_name: str,
                    kickoff: str | None, probs: dict, model_probs: dict, odds: dict,
                    verdict_market: str | None, verdict_odds: float | None,
                    user_id: str | None = None) -> int:
    """Guarda (o actualiza, si sigue pendiente) la prediccion de un partido para ese usuario."""
    with conn() as c:
        where, params = _user_clause(user_id)
        row = c.execute(f"SELECT id, kickoff FROM predictions WHERE league=? AND home=? AND away=? AND status='pendiente'{where}",
                        (league, home, away, *params)).fetchone()
        data = (json.dumps(probs), json.dumps(model_probs), json.dumps(odds), verdict_market, verdict_odds)
        if row:
            c.execute("UPDATE predictions SET updated_at=?, probs=?, model_probs=?, odds=?, verdict_market=?,"
                      " verdict_odds=?, kickoff=COALESCE(?, kickoff), home_name=?, away_name=? WHERE id=?",
                      (_now(), *data, kickoff, home_name, away_name, row["id"]))
            return row["id"]
        return c.insert(
            "INSERT INTO predictions (created_at, updated_at, league, home, away, home_name, away_name, kickoff,"
            " probs, model_probs, odds, verdict_market, verdict_odds, user_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (_now(), _now(), league, home, away, home_name, away_name, kickoff, *data, user_id))


def _pred(r) -> dict:
    d = dict(r)
    for k in ("probs", "model_probs", "odds"):
        d[k] = json.loads(d[k] or "{}")
    return d


def pending_predictions() -> list[dict]:
    """Todas las pendientes, de todos los usuarios (la liquidacion es global)."""
    with conn() as c:
        return [_pred(r) for r in c.execute("SELECT * FROM predictions WHERE status='pendiente'")]


def finished_predictions(user_id: str | None = None, all_users: bool = False) -> list[dict]:
    with conn() as c:
        where, params = ("", ()) if all_users else _user_clause(user_id)
        return [_pred(r) for r in c.execute(
            f"SELECT * FROM predictions WHERE status='terminado'{where} ORDER BY settled_at DESC", params)]


def list_predictions(user_id: str | None = None, limit: int = 60) -> list[dict]:
    with conn() as c:
        where, params = _user_clause(user_id, "WHERE")
        return [_pred(r) for r in c.execute(
            f"SELECT * FROM predictions{where} ORDER BY CASE status WHEN 'pendiente' THEN 0 ELSE 1 END,"
            " COALESCE(settled_at, updated_at) DESC LIMIT ?", (*params, limit))]


def count_pending(user_id: str | None = None) -> int:
    with conn() as c:
        where, params = _user_clause(user_id)
        return c.execute(f"SELECT COUNT(*) AS n FROM predictions WHERE status='pendiente'{where}", params).fetchone()["n"]


def finish_prediction(pred_id: int, hg: int, ag: int) -> None:
    with conn() as c:
        c.execute("UPDATE predictions SET status='terminado', hg=?, ag=?, settled_at=? WHERE id=?",
                  (hg, ag, _now(), pred_id))


def void_prediction(pred_id: int) -> None:
    """El partido no se jugo (aplazado o cancelado): sale de pendientes sin contar en las estadisticas.
    Las apuestas automaticas ligadas quedan nulas (se devuelve lo apostado)."""
    with conn() as c:
        c.execute("UPDATE predictions SET status='anulado', settled_at=? WHERE id=?", (_now(), pred_id))
        c.execute("UPDATE bets SET status='nula', profit=0, auto=1 WHERE prediction_id=? AND status='pendiente'",
                  (pred_id,))


def delete_prediction(pred_id: int, user_id: str | None = None, any_user: bool = False) -> None:
    with conn() as c:
        where, params = ("", ()) if any_user else _user_clause(user_id)
        c.execute(f"DELETE FROM predictions WHERE id=?{where}", (pred_id, *params))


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
        if row and str(row["seen_at"])[:10] == _now()[:10]:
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
    """Ajustes globales del modelo (w_model, calibracion)."""
    with conn() as c:
        r = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r["value"]) if r else default


def set_setting(key: str, value) -> None:
    with conn() as c:
        c.execute("INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value)))


def get_user_settings(user_id: str) -> dict:
    with conn() as c:
        return {r["key"]: json.loads(r["value"]) for r in
                c.execute("SELECT key, value FROM user_settings WHERE user_id=?", (user_id,))}


def set_user_settings(user_id: str, values: dict) -> dict:
    with conn() as c:
        for k, v in values.items():
            c.execute("INSERT INTO user_settings (user_id, key, value) VALUES (?,?,?) "
                      "ON CONFLICT(user_id, key) DO UPDATE SET value=excluded.value", (user_id, k, json.dumps(v)))
    return get_user_settings(user_id)


def delete_user_data(user_id: str) -> None:
    """Borra todo lo del usuario (derecho a eliminar la cuenta)."""
    with conn() as c:
        for t in ("bets", "predictions", "user_settings"):
            c.execute(f"DELETE FROM {t} WHERE user_id=?", (user_id,))
