"""API + panel web. Ejecutar:  .venv\\Scripts\\python -m uvicorn app.main:app --reload"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import backtest, config, db, llm, quota, results, service, telegram_bot
from app.auth import CurrentUser, RequiredUser, uid
from app.data import api_football, espn, sharp


def _keep_awake() -> None:
    """Render gratis duerme el servidor tras 15 min sin visitas y el bot tarda en responder.
    Cada 8 min el servidor se visita a sí mismo por su dirección pública (además del cron de GitHub,
    que a veces llega tarde) y de paso liquida cupones y manda avisos del bot."""
    import time

    import requests
    url = os.environ["RENDER_EXTERNAL_URL"].rstrip("/")
    while True:
        time.sleep(8 * 60)
        try:
            requests.get(f"{url}/api/health", timeout=30)
            results.settle_pending()
            telegram_bot.cron_tick()
        except Exception as e:  # noqa: BLE001
            print("[despierto] falló:", e)


@asynccontextmanager
async def lifespan(_app):
    with db.conn():
        pass  # crea o migra el esquema al arrancar
    if not config.DISABLE_BACKGROUND:
        results.start_background(10)  # trae resultados reales cada 10 minutos
    if os.getenv("PREWARM", "1") != "0" and not os.getenv("PYTEST_CURRENT_TEST"):
        import threading
        threading.Thread(target=service.prewarm, daemon=True, name="precalentar").start()
    if os.getenv("RENDER_EXTERNAL_URL") and os.getenv("KEEP_AWAKE", "1") != "0":
        import threading
        threading.Thread(target=_keep_awake, daemon=True, name="despierto").start()
    # Bot de Telegram (solo si TELEGRAM_BOT_TOKEN existe). En la nube el cron hace las revisiones.
    telegram_bot.start(background=not config.DISABLE_BACKGROUND)
    yield


app = FastAPI(title="PitchAlpha", lifespan=lifespan)
STATIC = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")

_LOCAL_ORIGINS = ["http://localhost:8000", "http://127.0.0.1:8000", "http://localhost:5173"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_LOCAL_ORIGINS + config.ALLOWED_ORIGINS,
    allow_origin_regex=r"^(chrome-extension|capacitor|ionic)://.*$",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _wrap(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e))


def _can_save(user) -> bool:
    """Con cuentas activas, solo se guarda lo de usuarios identificados
    (asi dos desconocidos no mezclan sus registros en un servidor publico)."""
    return user is not None or not config.auth_enabled()


class AnalyzeIn(BaseModel):
    league: str
    home: str
    away: str
    odds: dict[str, float] = {}
    bankroll: float | None = Field(None, gt=0, lt=1e12)
    w_model: float | None = Field(None, ge=0, le=1)
    fixture_id: int | None = None
    consensus: dict[str, float] | None = None
    kickoff: str | None = None
    preview: bool = False  # solo mostrar lo más probable al elegir el partido (no se guarda)


class BetIn(BaseModel):
    match: str = Field(max_length=200)
    market: str = Field(max_length=120)
    odds: float = Field(gt=1, lt=1000)
    stake: float = Field(gt=0, lt=1e12)
    model_prob: float | None = None
    edge: float | None = None
    market_code: str | None = None
    prediction_id: int | None = None


class SettleIn(BaseModel):
    status: str


class SettingsIn(BaseModel):
    bankroll: float | None = Field(None, gt=0, lt=1e12)
    league: str | None = Field(None, max_length=20)
    theme: str | None = Field(None, max_length=10)


# ------------------------------------------------------------------ web / PWA

@app.get("/")
def index():
    # no-cache: el navegador revisa siempre si hay versión nueva (si no, tras publicar se ve la vieja)
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/privacidad")
def privacy():
    return FileResponse(STATIC / "privacidad.html")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    return FileResponse(STATIC / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/api/health")
def health():
    return {"ok": True, "db": "postgres" if db.is_postgres() else "sqlite"}


@app.get("/api/status")
def status():
    return {"llm": llm.enabled(), "llm_provider": config.LLM_PROVIDER,
            "api_football": api_football.enabled(), "bankroll": config.BANKROLL,
            "min_edge": config.MIN_EDGE, "sharp_min_edge": config.SHARP_MIN_EDGE,
            "sharp_enabled": sharp.enabled(), "sharp_quota": sharp.quota().get("remaining"), "kelly_fraction": config.KELLY_FRACTION,
            "max_stake_pct": config.MAX_STAKE_PCT, "xg_weight": config.XG_WEIGHT,
            "w_model": results.current_w_model(),
            "extension_path": str(config.ROOT / "extension"),
            "auth_enabled": config.auth_enabled(),
            "supabase_url": config.SUPABASE_URL or None,
            "supabase_anon_key": config.SUPABASE_ANON_KEY or None}


# ------------------------------------------------------------------ cuenta

@app.get("/api/me")
def me(user: CurrentUser):
    """Quien soy y mis ajustes. Sin token: modo local."""
    if user is None:
        return {"user": None, "auth_enabled": config.auth_enabled(), "settings": {"bankroll": config.BANKROLL}}
    st = quota.public_settings(db.get_user_settings(user.id))
    st.setdefault("bankroll", config.BANKROLL)
    return {"user": user.public(), "auth_enabled": True, "settings": st, "ai": quota.status(user)}


@app.put("/api/me/settings")
def me_settings(body: SettingsIn, user: RequiredUser):
    values = {k: v for k, v in body.model_dump().items() if v is not None}
    return {"settings": quota.public_settings(db.set_user_settings(user.id, values))}


class LlmKeyIn(BaseModel):
    key: str = Field(min_length=1, max_length=300)


@app.get("/api/me/ai")
def me_ai(user: CurrentUser):
    """Cupo de IA de hoy y si usa clave propia (nunca devuelve la clave)."""
    return quota.status(user)


@app.put("/api/me/llm-key")
def me_llm_key(body: LlmKeyIn, user: RequiredUser):
    """Guarda la clave gratis de Groq de la persona, cifrada. Se prueba antes de guardar."""
    return quota.save_key(user, body.key)


@app.delete("/api/me/llm-key")
def me_llm_key_delete(user: RequiredUser):
    return quota.delete_key(user)


@app.delete("/api/me")
def me_delete(user: RequiredUser):
    """Borra todos los datos del usuario en esta app (la cuenta de Google no se toca)."""
    db.delete_user_data(user.id)
    return {"ok": True}


# ------------------------------------------------------------------ analisis

@app.get("/api/leagues")
def leagues():
    return service.leagues()


@app.get("/api/teams")
def teams(league: str):
    return _wrap(service.current_teams, league)


@app.get("/api/ratings")
def ratings(league: str):
    return _wrap(lambda: service.get_model(league)[0].ratings())


def _analyze(body: AnalyzeIn, user, save: bool = True):
    odds = {k: v for k, v in body.odds.items() if v and v > 1}
    return _wrap(service.analyze, body.league, body.home, body.away, odds,
                 body.bankroll, body.w_model, body.fixture_id, body.consensus,
                 kickoff=body.kickoff, save=save and _can_save(user), user_id=uid(user))


@app.post("/api/analyze")
def analyze(body: AnalyzeIn, user: CurrentUser):
    return _analyze(body, user, save=not body.preview)


@app.post("/api/explain")
def explain(body: AnalyzeIn, user: CurrentUser):
    key = quota.key_for(user, "explain")  # cupo diario o clave propia
    return service.explain(_analyze(body, user, save=False), api_key=key)


@app.get("/api/results")
def results_report(user: CurrentUser):
    return _wrap(results.report, uid(user))


@app.post("/api/results/refresh")
def results_refresh(user: CurrentUser, x_cron_token: Annotated[str | None, Header()] = None):
    """La llama el boton de la web, el hilo interno o el cron de GitHub Actions (con token)."""
    if config.auth_enabled() and user is None and not (config.CRON_TOKEN and x_cron_token == config.CRON_TOKEN):
        raise HTTPException(401, "Entra con Google o usa el token del cron")
    out = _wrap(results.settle_pending)
    try:
        out["telegram"] = telegram_bot.cron_tick()  # cupones del bot y avisos de resultados
    except Exception as e:  # noqa: BLE001 - el bot nunca tumba la liquidacion
        out["telegram"] = {"error": str(e)}
    return out


@app.post("/api/telegram/webhook")
async def telegram_webhook(request: Request,
                           x_telegram_bot_api_secret_token: Annotated[str | None, Header()] = None):
    """Telegram llama aqui con cada mensaje (modo nube). Responde al instante y procesa aparte."""
    import hmac
    if not telegram_bot.enabled() or not hmac.compare_digest(
            x_telegram_bot_api_secret_token or "", telegram_bot.webhook_secret()):
        raise HTTPException(403, "No autorizado")
    telegram_bot.submit(await request.json())
    return {"ok": True}


@app.get("/api/predictions/{pred_id}/review")
def prediction_review(pred_id: int, user: CurrentUser):
    """Despues del partido: por que acertamos o fallamos, con datos del partido real."""
    from app import review
    if not _can_save(user):
        raise HTTPException(401, "Entra con Google para ver tu historial")
    try:
        return review.get(pred_id, uid(user))
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/predictions/{pred_id}")
def delete_prediction(pred_id: int, user: CurrentUser):
    db.delete_prediction(pred_id, uid(user))
    return {"ok": True}


@app.get("/api/week")
def week(league: str):
    if league not in config.LEAGUE_BY_KEY:
        raise HTTPException(400, "Liga invalida")
    return _wrap(service._week_cached, league)


class QuickIn(BaseModel):
    home: str = Field(max_length=120)
    away: str = Field(max_length=120)
    odds: dict[str, float] = {}
    bankroll: float | None = Field(None, gt=0, lt=1e12)
    save: bool = True
    start: str | None = None


class QuickBatchIn(BaseModel):
    items: list[dict] = Field(max_length=40)
    bankroll: float | None = Field(None, gt=0, lt=1e12)


@app.post("/api/quick")
def quick(body: QuickIn, user: CurrentUser):
    odds = {k: v for k, v in body.odds.items() if v and v > 1}
    return _wrap(service.quick, body.home, body.away, odds, body.save and _can_save(user), body.bankroll,
                 body.start, user_id=uid(user))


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


# ------------------------------------------------------------------ apuestas

@app.get("/api/bets")
def bets(user: CurrentUser):
    if not _can_save(user):
        return {"bets": [], "stats": db.stats("__nadie__"), "login_required": True}
    return {"bets": db.list_bets(uid(user)), "stats": db.stats(uid(user))}


@app.post("/api/bets")
def add_bet(b: BetIn, user: CurrentUser):
    if not _can_save(user):
        raise HTTPException(401, "Entra con Google para guardar tus apuestas")
    return {"id": db.add_bet(b.match, b.market, b.odds, b.stake, b.model_prob, b.edge,
                             b.market_code, b.prediction_id, user_id=uid(user))}


@app.post("/api/bets/{bet_id}/settle")
def settle(bet_id: int, s: SettleIn, user: CurrentUser):
    _wrap(db.settle, bet_id, s.status, user_id=uid(user))
    return {"ok": True}


@app.delete("/api/bets/{bet_id}")
def delete_bet(bet_id: int, user: CurrentUser):
    db.delete(bet_id, uid(user))
    return {"ok": True}
