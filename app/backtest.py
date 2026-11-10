"""Backtesting walk-forward: simula apostar en el pasado SIN mirar el futuro.

Para cada semana se reentrena el modelo solo con partidos anteriores, se
comparan sus probabilidades con las cuotas de ese momento y se registra el
resultado de cada apuesta con valor. Es la unica forma honesta de saber si
el modelo tiene ventaja antes de arriesgar dinero real.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from app import betting
from app.data import historical
from app.model.dixon_coles import DixonColes


def _outcome(market: str, hg: int, ag: int) -> bool:
    return {
        "1": hg > ag, "X": hg == ag, "2": hg < ag,
        "OVER_2.5": hg + ag > 2.5, "UNDER_2.5": hg + ag < 2.5,
    }[market]


def run(league: str, test_season: int | None = None, min_edge: float = 0.05,
        w_model: float = 0.6, kelly_fraction: float = 0.25, max_stake: float = 0.03,
        markets: tuple[str, ...] = ("1", "X", "2", "OVER_2.5", "UNDER_2.5"),
        max_odds: float = 6.0, xg_weight: float = 0.0) -> dict:
    test_season = test_season or historical.current_season_start() - 1
    df = historical.load_league(league, seasons=historical.current_season_start() - test_season + 3)
    test = df[df["season"] == test_season].dropna(subset=["odds_h", "odds_d", "odds_a"])
    if test.empty:
        raise RuntimeError("No hay datos con cuotas para esa temporada")

    bets = []
    probs_log = []
    bankroll = 1000.0
    curve = [{"date": str(test["date"].min().date()), "bankroll": bankroll}]
    # Empezar tras 4 semanas de temporada para que el modelo vea a los ascendidos
    start = test["date"].min() + pd.Timedelta(days=28)
    weeks = pd.date_range(start, test["date"].max() + pd.Timedelta(days=7), freq="7D")

    for wk_start in weeks:
        wk_end = wk_start + pd.Timedelta(days=7)
        games = test[(test["date"] >= wk_start) & (test["date"] < wk_end)]
        if games.empty:
            continue
        train = df[df["date"] < wk_start]
        model = DixonColes(xg_weight=xg_weight).fit(train, ref_date=wk_start)
        for _, g in games.iterrows():
            try:
                pred = model.predict(g["home"], g["away"])
            except KeyError:
                continue
            book = {"1": g["odds_h"], "X": g["odds_d"], "2": g["odds_a"],
                    "OVER_2.5": g["odds_o25"], "UNDER_2.5": g["odds_u25"]}
            book = {k: float(v) for k, v in book.items() if k in markets and pd.notna(v)}
            mk = pred["markets"]
            fair = betting.remove_margin([g["odds_h"], g["odds_d"], g["odds_a"]])
            res = 0 if g["hg"] > g["ag"] else (1 if g["hg"] == g["ag"] else 2)
            probs_log.append(([mk["1"], mk["X"], mk["2"]], fair, res))

            for ev in betting.evaluate(mk, book, bankroll=1, min_edge=min_edge, w_model=w_model):
                if not ev["value"] or ev["odds"] > max_odds:
                    continue
                won = _outcome(ev["market"], g["hg"], g["ag"])
                stake = betting.kelly_stake(ev["p_final"], ev["odds"], bankroll,
                                            kelly_fraction, max_stake)
                pnl = stake * (ev["odds"] - 1) if won else -stake
                bankroll += pnl
                bets.append({
                    "date": str(g["date"].date()), "match": f"{g['home']} vs {g['away']}",
                    "market": ev["market"], "odds": ev["odds"], "edge": ev["edge"],
                    "p": ev["p_final"], "won": bool(won),
                    "flat_pnl": (ev["odds"] - 1) if won else -1.0,
                    "kelly_stake": stake, "kelly_pnl": round(pnl, 2),
                })
        curve.append({"date": str(wk_end.date()), "bankroll": round(bankroll, 2)})

    return _summary(league, test_season, bets, probs_log, curve, bankroll)


def _brier(probs, res):
    o = np.zeros(3)
    o[res] = 1
    return float(np.sum((np.array(probs) - o) ** 2))


def _summary(league, season, bets, probs_log, curve, bankroll):
    b = pd.DataFrame(bets)
    brier_model = np.mean([_brier(m, r) for m, _, r in probs_log]) if probs_log else None
    brier_market = np.mean([_brier(f, r) for _, f, r in probs_log]) if probs_log else None
    by_market = []
    if len(b):
        for mkt, grp in b.groupby("market"):
            by_market.append({"market": mkt, "bets": len(grp),
                              "hit_rate": round(grp["won"].mean(), 3),
                              "roi_flat": round(grp["flat_pnl"].sum() / len(grp), 4)})
    n = len(b)
    return {
        "league": league, "season": f"{season}/{season + 1}",
        "matches_evaluated": len(probs_log),
        "bets": n,
        "hit_rate": round(b["won"].mean(), 3) if n else 0,
        "avg_odds": round(b["odds"].mean(), 2) if n else 0,
        "roi_flat": round(b["flat_pnl"].sum() / n, 4) if n else 0,
        "profit_units_flat": round(b["flat_pnl"].sum(), 2) if n else 0,
        "kelly_start": 1000, "kelly_end": round(bankroll, 2),
        "max_drawdown": _max_dd([c["bankroll"] for c in curve]),
        "brier_model": round(brier_model, 4) if brier_model else None,
        "brier_market": round(brier_market, 4) if brier_market else None,
        "by_market": by_market,
        "curve": curve,
        "last_bets": bets[-40:],
    }


def _max_dd(values):
    peak, dd = values[0], 0.0
    for v in values:
        peak = max(peak, v)
        dd = max(dd, (peak - v) / peak if peak else 0)
    return round(dd, 4)
