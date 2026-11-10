"""API + panel web. Ejecutar:  .venv\\Scripts\\python -m uvicorn app.main:app --reload"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from contextlib import asynccontextmanager

from app import backtest, config, db, llm, results, service
from app.data import api_football, espn


@asynccontextmanager
async def lifespan(_app):
    results.start_background(10)  # trae resultados reales cada 10 minutos
    yield


app = FastAPI(title="Cuota Justa", lifespan=lifespan)
STATIC = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _wrap(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e))


class AnalyzeIn(BaseModel):
    league: str
    home: str
    away: str
    odds: dict[str, float] = {}
    bankroll: float | None = None
    w_model: float | None = None
    fixture_id: int | None = None
    consensus: dict[str, float] | None = None
    kickoff: str | None = None


class BetIn(BaseModel):
    match: str
    market: str
    odds: float
    stake: float
    model_prob: float | None = None
    edge: float | None = None
    market_code: str | None = None
    prediction_id: int | None = None


class SettleIn(BaseModel):
    status: str


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/status")
def status():
    return {"llm": llm.enabled(), "llm_provider": config.LLM_PROVIDER,
            "api_football": api_football.enabled(), "bankroll": config.BANKROLL,
            "min_edge": config.MIN_EDGE, "kelly_fraction": config.KELLY_FRACTION,
            "max_stake_pct": config.MAX_STAKE_PCT, "xg_weight": config.XG_WEIGHT,
            "w_model": results.current_w_model(),
            "extension_path": str(config.ROOT / "extension")}


@app.get("/api/leagues")
def leagues():
    return service.leagues()


@app.get("/api/teams")
def teams(league: str):
    return _wrap(service.current_teams, league)


@app.get("/api/ratings")
def ratings(league: str):
    return _wrap(lambda: service.get_model(league)[0].ratings())


def _analyze(body: AnalyzeIn, save: bool = True):
    odds = {k: v for k, v in body.odds.items() if v and v > 1}
    return _wrap(service.analyze, body.league, body.home, body.away, odds,
                 body.bankroll, body.w_model, body.fixture_id, body.consensus,
                 kickoff=body.kickoff, save=save)


@app.post("/api/analyze")
def analyze(body: AnalyzeIn):
    return _analyze(body)


@app.post("/api/explain")
def explain(body: AnalyzeIn):
    return service.explain(_analyze(body, save=False))


@app.get("/api/results")
def results_report():
    return _wrap(results.report)


@app.post("/api/results/refresh")
def results_refresh():
    return _wrap(results.settle_pending)


@app.delete("/api/predictions/{pred_id}")
def delete_prediction(pred_id: int):
    db.delete_prediction(pred_id)
    return {"ok": True}


@app.get("/api/week")
def week(league: str):
    return _wrap(service.week, league)


class QuickIn(BaseModel):
    home: str
    away: str
    odds: dict[str, float] = {}
    bankroll: float | None = None
    save: bool = True
    start: str | None = None


class QuickBatchIn(BaseModel):
    items: list[dict]
    bankroll: float | None = None


@app.post("/api/quick")
def quick(body: QuickIn):
    odds = {k: v for k, v in body.odds.items() if v and v > 1}
    return _wrap(service.quick, body.home, body.away, odds, body.save, body.bankroll, body.start)


@app.post("/api/quick-batch")
def quick_batch(body: QuickBatchIn):
    return _wrap(service.quick_batch, body.items, body.bankroll)


@app.get("/api/betplay-odds")
def betplay_odds(league: str, home: str | None = None, away: str | None = None):
    """Cuotas de BetPlay que trajo la extension (del partido o de toda la liga)."""
    rows = db.get_bp_odds(league, home, away)
    if home and away:
        return rows[0] if rows else {"found": False}
    return {f"{r['home']}|{r['away']}": r for r in rows}


@app.get("/api/match-center")
def match_center(league: str, home: str, away: str, event_id: str | None = None):
    return _wrap(service.match_center, league, home, away, event_id)


@app.get("/api/find-match")
def find_match(home: str, away: str):
    return _wrap(service.find_match, home, away)


@app.get("/api/crests")
def crests(league: str):
    return _wrap(service.crests, league)


@app.get("/img/{kind}/{variant}/{img_id}.png")
def img(kind: str, variant: str, img_id: str):
    data = espn.image(kind, variant, img_id)
    if data is None:
        raise HTTPException(404, "Imagen no disponible")
    return Response(data, media_type="image/png", headers={"Cache-Control": "public, max-age=604800"})


@app.get("/api/upcoming")
def upcoming(league: str):
    src, lid = league.split(":")
    if src != "af":
        raise HTTPException(400, "Proximos partidos solo disponible para ligas de API-Football")
    return _wrap(api_football.upcoming, int(lid))


@app.get("/api/scorers")
def scorers(league: str):
    src, lid = league.split(":")
    if src != "af":
        raise HTTPException(400, "Solo para ligas de API-Football")
    return _wrap(api_football.top_scorers, int(lid))


@app.get("/api/backtest")
def run_backtest(league: str, season: int | None = None, w_model: float = 0.6,
                 min_edge: float = 0.05, xg_weight: float | None = None):
    code = league.split(":")[-1]
    if code not in config.HISTORICAL_LEAGUES:
        raise HTTPException(400, "Backtest disponible solo para ligas con historico de cuotas")
    xw = config.XG_WEIGHT if xg_weight is None else xg_weight
    return _wrap(backtest.run, code, season, min_edge, w_model, xg_weight=xw)


@app.get("/api/bets")
def bets():
    return {"bets": db.list_bets(), "stats": db.stats()}


@app.post("/api/bets")
def add_bet(b: BetIn):
    return {"id": db.add_bet(b.match, b.market, b.odds, b.stake, b.model_prob, b.edge,
                             b.market_code, b.prediction_id)}


@app.post("/api/bets/{bet_id}/settle")
def settle(bet_id: int, s: SettleIn):
    _wrap(db.settle, bet_id, s.status)
    return {"ok": True}


@app.delete("/api/bets/{bet_id}")
def delete_bet(bet_id: int):
    db.delete(bet_id)
    return {"ok": True}
