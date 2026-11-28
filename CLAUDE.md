# Cuota Justa — contexto para Claude y sus agentes

App que dice, en palabras simples, si una cuota de BetPlay vale la pena y cuánto apostar.
Usuario objetivo: apostador colombiano sin conocimientos técnicos. Todo en español de Colombia, tuteo, sin jerga.

## Cómo correr
- Backend + web: `.venv\Scripts\python -m uvicorn app.main:app --port 8000` → http://localhost:8000
- Instalar deps: `.venv\Scripts\python -m pip install -r requirements.txt`
- Tests: `.venv\Scripts\python -m pytest -q` (carpeta `tests/`)
- Extensión: `chrome://extensions` → modo desarrollador → cargar `extension/`
- Claves en `.env` (nunca se commitea). Plantilla en `.env.example`.

## Arquitectura (resumen)
- `app/main.py` endpoints FastAPI; `app/service.py` lógica (analyze, quick, week, match_center, find_match)
- `app/model/dixon_coles.py` + `app/model/xg.py` modelo; `app/betting.py` margen/valor/Kelly; `app/backtest.py`
- `app/results.py` liquida predicciones con marcadores de ESPN cada 10 min y calibra `w_model`
- `app/llm.py` lectura del partido con IA gratis (Groq por defecto; también Gemini/OpenRouter), salida JSON
- `app/db.py` SQLite `data.db`: tablas `bets`, `predictions`, `betplay_odds`, `settings` (hoy sin usuarios)
- `app/data/` fuentes: ESPN (resultados/programación/escudos), football-data.co.uk (histórico + cuotas), API-Football (bajas)
- `app/static/index.html` toda la web (HTML+CSS+JS en un archivo, páginas `#p-analizar`, `#p-apuestas`, `#p-conectar`, `#p-resultados`, `#p-como`)
- `extension/` MV3: `content.js` detecta partidos en BetPlay (3 botones de cuota con "Empate" al medio) y llama `/api/quick`, `/api/quick-batch`, `/api/match-center`; `background.js`, `popup.*`

## Reglas que no se negocian
1. **Nunca automatizar apuestas ni leer la cuenta de BetPlay.** Sus términos lo prohíben; la extensión solo lee lo que la persona ya ve. Nada de scraping del servidor a BetPlay/Kambi.
2. **Cada cambio al modelo pasa el backtest** (`/api/backtest`) y se reportan Brier y ROI antes y después. Si empeora, no entra.
3. **Nunca prometer ganancias.** La interfaz y la IA hablan de "X de cada 100", "ventaja pequeña", "apuesta solo lo que puedas perder". Mayores de 18.
4. **Costo $0**: solo servicios con plan gratuito (Groq/Gemini, Supabase, GitHub, Render/Hugging Face Spaces, Cloudflare Pages).
5. **Secretos solo en `.env` o en variables del host.** Nunca en código, commits, extensión ni HTML.
6. **Explicar el porqué siempre**: toda recomendación muestra probabilidad nuestra vs. la que supone la cuota, y de dónde sale.
7. El modo local sin cuenta debe seguir funcionando aunque se agreguen cuentas con Google.

## Dirección del producto (2026)
- Cuentas **solo con Google** (Supabase Auth, proveedor Google únicamente). Mismo usuario en web, extensión y app móvil.
- Datos por usuario: presupuesto, apuestas, predicciones, ajustes. SQLite local sigue para modo sin cuenta; Postgres de Supabase para cuentas.
- App móvil: primero PWA instalable (gratis), luego Capacitor para APK Android.
- Plan detallado en `docs/PLAN.md`.

## Equipo de agentes (`.claude/agents/`)
`ejecutivo-producto`, `usuario-apostador`, `disenador-ux`, `pronosticador-ia`, `ingeniero-datos`, `backend-cuentas`,
`frontend-multiplataforma`, `tester-qa`, `seguridad`, `infraestructura`. Se coordinan con `/sprint <objetivo>`.
Los agentes que revisan (ejecutivo, usuario, seguridad) no editan código: entregan hallazgos; los que construyen sí.
