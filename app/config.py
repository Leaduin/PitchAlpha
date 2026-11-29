import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

CACHE_DIR = Path(os.getenv("CACHE_DIR") or ROOT / "cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(os.getenv("DB_PATH") or ROOT / "data.db")

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "groq").lower()
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "")

API_FOOTBALL_KEY = os.getenv("API_FOOTBALL_KEY", "")

BANKROLL = float(os.getenv("BANKROLL", "500000"))
KELLY_FRACTION = float(os.getenv("KELLY_FRACTION", "0.25"))
MAX_STAKE_PCT = float(os.getenv("MAX_STAKE_PCT", "0.03"))
MIN_EDGE = float(os.getenv("MIN_EDGE", "0.05"))
# Referencia Pinnacle (The Odds API). Ventaja minima frente a su cuota justa para recomendar.
SHARP_MIN_EDGE = float(os.getenv("SHARP_MIN_EDGE", "0.03"))
# El modelo solo NO le gano al mercado en el backtest (-10%): sin Pinnacle no se recomienda apostar.
MODEL_ONLY_BETS = os.getenv("MODEL_ONLY_BETS", "0") == "1"
# Peso del xG por tiros frente a los goles reales al entrenar (0 = solo goles)
XG_WEIGHT = float(os.getenv("XG_WEIGHT", "0.5"))

# ---------- Cuentas (solo Google, via Supabase Auth) ----------
# Si SUPABASE_URL esta vacio, la app corre en modo local sin cuentas (como siempre).
SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "")      # publica: va al navegador y a la extension
SUPABASE_JWT_SECRET = os.getenv("SUPABASE_JWT_SECRET", "")  # secreta: solo en el servidor (HS256 legado)
# Base de datos: vacio = SQLite local; URL de Postgres (Supabase) = datos por usuario en la nube
DATABASE_URL = os.getenv("DATABASE_URL", "")
# Origenes permitidos (separados por coma). localhost siempre esta permitido.
ALLOWED_ORIGINS = [o.strip().rstrip("/") for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]
# Token para que GitHub Actions dispare la liquidacion de resultados (POST /api/results/refresh)
CRON_TOKEN = os.getenv("CRON_TOKEN", "")
# 1 = no arrancar el hilo de resultados (un cron externo hace el trabajo)
DISABLE_BACKGROUND = os.getenv("DISABLE_BACKGROUND", "") in ("1", "true", "yes")


def auth_enabled() -> bool:
    return bool(SUPABASE_URL and SUPABASE_ANON_KEY)


# Todas las ligas disponibles, sin claves.
#   key "fd:XX" -> historico europeo football-data (con tiros y cuotas; permite backtest)
#   key "fx:XXX" -> ligas extra de football-data (resultados + cuotas de cierre)
#   key "es:slug" -> solo ESPN (resultados y programacion)
# "espn" es el slug usado para saber que partidos vienen.
# "fx_country" / "fx_league": nombres en new_league_fixtures.csv (cuotas de otras casas)
LEAGUES = [
    {"key": "es:col.1", "name": "Colombia · Liga BetPlay", "espn": "col.1"},
    {"key": "fd:E0", "name": "Inglaterra · Premier League", "espn": "eng.1"},
    {"key": "fd:SP1", "name": "España · La Liga", "espn": "esp.1"},
    {"key": "fd:I1", "name": "Italia · Serie A", "espn": "ita.1"},
    {"key": "fd:D1", "name": "Alemania · Bundesliga", "espn": "ger.1"},
    {"key": "fd:F1", "name": "Francia · Ligue 1", "espn": "fra.1"},
    {"key": "fd:N1", "name": "Países Bajos · Eredivisie", "espn": "ned.1"},
    {"key": "fd:P1", "name": "Portugal · Primeira Liga", "espn": "por.1"},
    {"key": "fd:E1", "name": "Inglaterra · Championship", "espn": "eng.2"},
    {"key": "fx:ARG", "name": "Argentina · Liga Profesional", "espn": "arg.1", "fx_country": "Argentina"},
    {"key": "fx:BRA", "name": "Brasil · Serie A", "espn": "bra.1", "fx_country": "Brazil"},
    {"key": "fx:MEX", "name": "México · Liga MX", "espn": "mex.1", "fx_country": "Mexico"},
    {"key": "fx:USA", "name": "Estados Unidos · MLS", "espn": "usa.1", "fx_country": "USA"},
]
LEAGUE_BY_KEY = {lg["key"]: lg for lg in LEAGUES}

# Ligas con historico de tiros + cuotas (las unicas donde corre el backtest)
HISTORICAL_LEAGUES = {
    "E0": "Inglaterra - Premier League",
    "E1": "Inglaterra - Championship",
    "SP1": "Espana - La Liga",
    "I1": "Italia - Serie A",
    "D1": "Alemania - Bundesliga",
    "F1": "Francia - Ligue 1",
    "N1": "Paises Bajos - Eredivisie",
    "P1": "Portugal - Primeira Liga",
}

# Ligas via API-Football (requiere API_FOOTBALL_KEY). id -> nombre
API_FOOTBALL_LEAGUES = {
    239: "Colombia - Liga BetPlay",
    13: "Copa Libertadores",
    11: "Copa Sudamericana",
    128: "Argentina - Liga Profesional",
    71: "Brasil - Serie A",
    262: "Mexico - Liga MX",
}
