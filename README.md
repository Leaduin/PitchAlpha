---
title: Cuota Justa
emoji: ⚽
colorFrom: green
colorTo: yellow
sdk: docker
app_port: 7860
pinned: false
---

# Cuota Justa (fútbol · BetPlay)

Te dice, en palabras simples, si una cuota de BetPlay vale la pena y cuánto apostar.

1. **Elige el partido**: de la lista de la semana (con las cuotas de ~8 casas) o a mano.
2. **Copia las cuotas de BetPlay**.
3. **Lee el veredicto**: "Apuesta a X, $14.000" o "Mejor no apostar", con la explicación
   ("calculamos 55 de cada 100; BetPlay supone 49"), una lectura del partido y una lista de
   cosas para revisar antes de apostar.

Por dentro: modelo Dixon-Coles con xG por tiros, mezcla con el consenso del mercado, Kelly
fraccionado con tope del 3% y Groq (`openai/gpt-oss-120b`, gratis) para la lectura del partido.
Si el modelo configurado deja de existir, se elige otro disponible automáticamente.

> **Ningún sistema gana siempre.** La casa cobra ~5-8% de margen en cada cuota. Lo máximo
> realista es una ventaja pequeña a largo plazo, y solo si el backtest y tu registro real lo
> demuestran. Apuesta solo lo que puedas perder.

## Extensión de Chrome para BetPlay (carpeta `extension/`)

Muestra Cuota Justa **dentro de BetPlay** y envía las cuotas que ves al sitio:

1. `chrome://extensions` → activa **Modo de desarrollador** → **Cargar extensión sin empaquetar** →
   elige la carpeta `extension`.
2. Con la app abierta (`iniciar.bat`), entra a BetPlay:
   - **Listas de partidos:** etiqueta `CJ · Apostar $15.000` o `CJ · No apostar` en cada partido y la
     cuota que conviene resaltada en verde con "VALOR".
   - **Página de un partido:** panel con veredicto, monto, lo más probable y bajas confirmadas;
     botón "Ya aposté" para registrar la apuesta (se liquida sola al terminar).
   - **En la app:** al elegir ese partido, sus cuotas de BetPlay aparecen puestas solas
     (`/api/betplay-odds`) y el veredicto se calcula; al volver de la pestaña de BetPlay se actualizan.
3. El ícono del balón abre los ajustes: conexión, presupuesto, mostrar/ocultar etiquetas.

Habla solo con la dirección de la app que configures (localhost o tu `https://` publicada; para esta
última pide permiso una sola vez); no apuesta, no hace clic y no lee tu cuenta. Con "Entrar con Google" en el
ícono del balón, lo que registras desde BetPlay queda en tu cuenta. Detecta los
partidos buscando grupos de 3 botones de cuota con "Empate" al medio (sirve en destacados,
listas y página del partido). Endpoints que usa: `/api/quick`, `/api/quick-batch`, `/api/match-center`.

## Bot de Telegram (`app/telegram_bot.py`)

Gestiona tus apuestas desde el celular. **No se conecta a tu cuenta de BetPlay**: te dice a quién
apostar y cuánto, tú entras a BetPlay y apuestas a mano.

1. En Telegram abre **@BotFather** → `/newbot` → copia el token.
2. Pégalo en `.env` como `TELEGRAM_BOT_TOKEN=...` y arranca la app (`iniciar.bat`); el bot arranca con ella
   (o solo el bot: `.venv\Scripts\python -m app.telegram_bot`).
3. Escríbele `/start` a tu bot: quedas como dueño y nadie más puede usarlo.

| Comando | Qué hace |
|---|---|
| `/hoy` | Partidos de las próximas 36 h con lo más probable y la cuota mínima que vale la pena |
| `/partido Pasto vs Junior 2.90 3.00 2.45` | Análisis con el porqué (cuotas opcionales), botón "Explicar con IA" y "Ya aposté" |
| `/combinada 3` | La doble/triple más probable, su probabilidad real y la cuota total mínima |
| `/pendientes` · `/resumen` · `/presupuesto 500000` | Apuestas abiertas, ganancias/ROI y presupuesto |
| 📸 pantallazo | De "Mis apuestas"/cupón: lo registra (sin duplicar por ID) y avisa al terminar. De una lista de cuotas: dice cuáles valen la pena |

Los pantallazos los lee un modelo con visión gratis (Groq `qwen/qwen3.8-27b`, `app/vision.py`). Los
cupones se liquidan solos con el marcador de ESPN cuando el partido es de una liga que analizamos;
los demás (Champions, Europa League…) se marcan con los botones de `/pendientes`.

## Cuotas de BetPlay con un clic (botón "Cuota Justa")

BetPlay (plataforma Kambi) bloquea la lectura automática de sus cuotas (responde 429), así que
el servidor no las descarga. En su lugar hay un **marcador** (bookmarklet):

1. Abre la sección **Conectar BetPlay** de la app y arrastra el botón "Cuota Justa" a la barra
   de favoritos (Ctrl+Shift+B para mostrarla).
2. En BetPlay abre un partido y toca el botón. Lee de tu pantalla el 1X2, más/menos 2.5,
   doble oportunidad y ambos marcan (botones `.KambiBC-betty-outcome` dentro de cada
   `.KambiBC-bet-offer-subcategory`) y abre la app con `#bp=<datos>`.
3. La app busca la liga y los equipos (`/api/find-match`), llena las cuotas y calcula el veredicto.

No hace peticiones a BetPlay ni toca tu cuenta: solo copia lo que ya ves. Si BetPlay cambia su
página, se actualiza el código en `BM_SRC` (index.html) y se vuelve a arrastrar el botón.
También puedes pegar texto copiado de BetPlay en la casilla "Pega aquí".

## Resultados reales y ajuste automático

- Cada "Ver veredicto" guarda la predicción (tabla `predictions` en `data.db`).
- Cada 30 minutos (y con el botón "Buscar resultados ahora") se busca el marcador oficial en
  ESPN. La predicción queda terminada y las apuestas registradas desde un veredicto se liquidan
  solas (ganada/perdida). Los partidos aplazados, abandonados o definidos por penales no se usan.
- Si el partido ya se había jugado cuando hiciste el análisis, no cuenta.
- Al entrar un resultado nuevo, el modelo de esa liga se reentrena en el siguiente análisis.
- Con 30 o más partidos reales con cuotas de BetPlay, la app elige sola cuánto confiar en sus
  estadísticas frente al mercado (`w_model`, el valor con menor log-loss sobre esos partidos).
- La sección **Resultados** muestra los aciertos, la ganancia de las recomendaciones, la
  comparación con BetPlay y si los porcentajes coinciden con la realidad.

## Por qué el agente no apuesta solo en BetPlay

BetPlay no tiene API pública y sus términos prohíben bots/automatización: te pueden cerrar la
cuenta con el saldo. Por eso el flujo es: **el agente analiza → tú copias las cuotas de BetPlay →
el agente dice si hay valor y cuánto → tú apuestas manualmente → registras el resultado.**

## Instalación (Windows)

```bash
python -m venv .venv
```
```bash
.venv\Scripts\python -m pip install -r requirements.txt
```
```bash
copy .env.example .env
```
Edita `.env` con tus claves (todas gratis):

| Clave | Para qué | Dónde |
|---|---|---|
| `LLM_API_KEY` (+ `LLM_PROVIDER=groq`) | Lectura del partido | https://console.groq.com/keys |
| `API_FOOTBALL_KEY` (opcional) | Lesiones/bajas reportadas | https://dashboard.api-football.com/register |

### Ligas (todas sin clave)

| Liga | Resultados | Próximos partidos | Cuotas de otras casas |
|---|---|---|---|
| Colombia · Liga BetPlay | ESPN | ESPN | — |
| 8 ligas europeas | football-data (con tiros) | ESPN | football-data |
| Argentina, Brasil, México, MLS | football-data | ESPN | football-data |

Escudos, colores y nombres completos de los equipos, y logos de las ligas, también vienen de ESPN.
Se descargan una vez (reducidos a 128 px) y se sirven desde `cache/img` por la ruta `/img/...`.

ESPN no es una API oficial: si cambia, la lista de partidos puede fallar (se puede elegir a mano).
La primera vez que abres Liga BetPlay se descargan ~2 temporadas día por día (1-2 minutos);
después queda en `cache/`. El backtest solo está disponible para las ligas europeas.

## Ejecutar

```bash
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```
Abre http://localhost:8000 (o doble clic en `iniciar.bat`).

Pruebas: `.venv\Scripts\python -m pip install -r requirements-dev.txt` y luego `.venv\Scripts\python -m pytest -q`.

## Una cuenta, tres clientes (web, extensión y celular)

- **Entrar con Google** es la única forma de tener cuenta (Supabase Auth, gratis). Sin cuenta la app funciona en
  modo local como siempre. Con cuenta, presupuesto, apuestas y veredictos se ven igual en la web, en la extensión
  de Chrome y en la app del celular.
- **App del celular**: es la misma web instalada como PWA (sin tienda, sin costo). En Android: Chrome → menú →
  *Instalar aplicación*; en iPhone: Safari → Compartir → *Agregar a pantalla de inicio*.
- **Publicarla gratis** (Supabase + Hugging Face Spaces o Render + GitHub Actions): guía paso a paso en
  [docs/DESPLIEGUE.md](docs/DESPLIEGUE.md). El encabezado YAML de este README es el que necesita Hugging Face.
- Endpoints nuevos: `GET /api/health`, `GET /api/me`, `PUT /api/me/settings`, `DELETE /api/me` (borra tus datos),
  `GET /privacidad`, `GET /manifest.webmanifest`, `GET /sw.js`. `POST /api/results/refresh` acepta `X-Cron-Token`.
- Variables: ver `.env.example` (`SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_JWT_SECRET`, `DATABASE_URL`,
  `ALLOWED_ORIGINS`, `CRON_TOKEN`, `DISABLE_BACKGROUND`).

## Cómo usarlo

1. **Analizar partido**: elige liga y equipos, copia las cuotas de BetPlay, pulsa *Analizar*.
   Filas en verde = apuestas con ventaja ≥ `MIN_EDGE`. *Explicar con IA* da el razonamiento y los riesgos.
2. **Próximos partidos** (API-Football): elige un partido y se abre el análisis con lesiones incluidas.
3. **Backtest**: simula una temporada pasada sin mirar el futuro. Úsalo antes de confiar en cualquier cambio.
4. **Mis apuestas**: registra cada apuesta y márcala ganada/perdida para medir tu ROI real.

## Resultados honestos del modelo actual

Backtest walk-forward contra las cuotas promedio del mercado (5 ligas × temporadas 2024/25 y 2025/26):

| Peso modelo | Ventaja mín. | Apuestas | ROI |
|---|---|---|---|
| 0.6 | 5% | 1733 | **-13%** |
| 0.3 | 3% | 676 | -15% |

El mercado predice mejor que el modelo (Brier score más bajo en todas las ligas). **Con solo
resultados y goles no se le gana a la casa.** No uses este modelo con dinero real todavía.

### Con xG por tiros (`XG_WEIGHT`)

Understat bloquea el acceso automatizado, así que el modelo usa un **xG aproximado por tiros**
(tiros al arco y fuera, de football-data.co.uk), ajustado por liga solo con datos pasados.
Backtest en 5 ligas × 3 temporadas (2023/24 a 2025/26):

| Peso xG | Brier modelo | Brier mercado | ROI (peso modelo 0.6, ventaja 5%) |
|---|---|---|---|
| 0 (solo goles) | 0.5919 | 0.5760 | -13.5% |
| 0.3 | 0.5899 | 0.5760 | -14.6% |
| **0.5 (defecto)** | **0.5898** | 0.5760 | -13.4% |
| 1 (solo xG) | 0.5940 | 0.5760 | -14.4% |

El xG mejora un poco la precisión, pero no alcanza al mercado ni cambia la rentabilidad. El xG
del panel sí sirve para detectar rachas de suerte (un equipo que gana con poco xG).

## Cómo mejorarlo (en orden de impacto)

1. **xG real por tiro** (posición, tipo de jugada): si consigues un CSV de xG con permiso de uso,
   se puede usar en lugar del xG por tiros (`app/model/xg.py`).
2. **Alineaciones y bajas** antes del partido (API-Football `fixtures/lineups`, `injuries`).
3. **Comparar con varias casas** (The Odds API, gratis 500 req/mes): apostar en BetPlay solo
   cuando su cuota está por encima del consenso (line shopping) es la ventaja más fiable.
4. **Medir CLV** (si tu cuota supera la de cierre, a la larga ganas): registra la cuota de cierre.
5. **Mercados menos eficientes**: ligas pequeñas, tarjetas, córners.

Cada mejora debe pasar el backtest antes de usarse.

## Equipo de agentes (Claude Code)

En `.claude/agents/` hay diez agentes con roles de un equipo de producto; `CLAUDE.md` tiene el contexto
compartido y `docs/PLAN.md` el plan (cuentas solo con Google, nube gratis, app móvil).

| Agente | Rol | ¿Edita código? |
|---|---|---|
| `ejecutivo-producto` | prioriza, define sprints, aprueba o rechaza | no |
| `usuario-apostador` | recorre la app como un apostador sin conocimientos técnicos y reporta fricción | no |
| `disenador-ux` | pantallas, lenguaje visual único, mostrar el porqué, mobile-first | sí |
| `pronosticador-ia` | modelo, estadísticas, backtest, lectura con IA gratis | sí |
| `ingeniero-datos` | fuentes, caché, límites, nombres, migraciones | sí |
| `backend-cuentas` | FastAPI, cuentas con Google (Supabase), datos por usuario | sí |
| `frontend-multiplataforma` | web, extensión de Chrome, PWA y app Android | sí |
| `tester-qa` | pytest, backtest de referencia, lista manual | solo pruebas |
| `seguridad` | secretos, auth, CORS, permisos, términos de BetPlay, juego responsable | no |
| `infraestructura` | Render/HF Spaces, Supabase, GitHub Actions, Dockerfile | sí |

Uso: `/sprint <objetivo>` coordina a todos (planear → construir → probar → seguridad → usuario → go/no-go).
Sin objetivo, toma el siguiente ítem de `docs/PLAN.md`. También puedes pedir un agente suelto:
"usa el agente usuario-apostador para revisar la pantalla de veredicto".

## Estructura

```
app/
  data/historical.py    resultados + cuotas gratis (football-data.co.uk)
  data/api_football.py  Liga BetPlay, próximos, lesiones, jugadores (API-Football)
  model/dixon_coles.py  modelo de goles con decaimiento temporal
  model/xg.py           xG aproximado por tiros
  betting.py            margen, valor esperado, Kelly
  backtest.py           simulación walk-forward
  llm.py                IA gratuita (Groq/Gemini/OpenRouter)
  auth.py               cuentas: verifica el token de Supabase (solo Google)
  db.py                 apuestas y predicciones por usuario (SQLite local o Postgres de Supabase)
  service.py, main.py   API FastAPI
  static/index.html     panel web (también PWA: manifest.webmanifest, sw.js, icons/)
tests/                  pruebas (pytest, sin red ni claves)
extension/              extensión de Chrome (MV3)
Dockerfile, render.yaml, .github/workflows/   publicar gratis y pruebas automáticas
```
