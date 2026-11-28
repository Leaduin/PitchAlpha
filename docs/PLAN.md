# Plan de Cuota Justa — una cuenta, tres clientes, costo cero

Actualizado: 16 de noviembre de 2026 (fases 0, 2, 3 y PWA construidas; faltan los pasos manuales de docs/DESPLIEGUE.md). Lo mantiene `ejecutivo-producto`; cada `/sprint` marca lo hecho.

## Objetivo
Que una persona entre con Google una sola vez y vea el mismo presupuesto, veredictos y apuestas en la web, en la extensión de Chrome (dentro de BetPlay) y en la app del celular. Que cada veredicto diga a quién, cuánto y por qué. Que siga costando $0.

## Decisiones tomadas
| Tema | Decisión | Alternativa descartada |
|---|---|---|
| Cuentas | Supabase Auth, **solo Google** | Firebase Auth (sirve, pero Supabase da Postgres gratis en el mismo sitio) |
| Base de datos | SQLite local sin cuenta; Postgres de Supabase con cuenta (misma capa `db.py`) | Reescribir todo a Postgres (rompe el modo local) |
| Backend | Render gratis o Hugging Face Spaces (Docker) | Railway/Fly (piden tarjeta o se acabó el plan gratis) |
| App móvil | PWA instalable primero; Capacitor para APK Android después | Flutter/React Native (segundo código base, un solo desarrollador) |
| IA | Groq gratis (gpt-oss-120b), respaldo Gemini gratis | Pagar API |
| Tareas programadas | GitHub Actions cron → `POST /api/results/refresh` | Hilo en el servidor (muere cuando el host se duerme) |

## Fases
### Fase 0 — Base para no romper nada (1 sprint)
- [x] `tests/` con TestClient: humo de API, modo sin claves, backtest de referencia (E0) guardado en `tests/referencia_backtest.json`.
- [x] `.github/workflows/ci.yml` corre pytest en cada push.
- [x] `/api/health`, `DISABLE_BACKGROUND`, Dockerfile, `.dockerignore`.

### Fase 1 — Porqué más claro y uso cómodo (1-2 sprints)
- [ ] Veredicto con barra visual "nosotros X de cada 100 · BetPlay supone Y" y una línea de porqué arriba del todo.
- [x] "Ya aposté" en un clic desde el veredicto (web y extensión), con confirmación.
- [x] Resultados: "este mes llevas +$X / -$X" en la primera pantalla.
- [x] Extensión: botón ocultar etiquetas sin abrir el popup; URL del servidor configurable.
- [ ] Validación de `usuario-apostador` antes y después.

### Fase 2 — Cuentas con Google (2 sprints)
- [x] `user_id` en `bets`, `predictions`, `betplay_odds`, `settings` (NULL = local). Migración idempotente.
- [x] Verificación del JWT de Supabase en FastAPI; `/api/me`; CORS con lista.
- [x] `DATABASE_URL` opcional → Postgres de Supabase. Sin `DATABASE_URL` → SQLite como hoy.
- [x] Web: botón "Entrar con Google" y "Usar sin cuenta"; token en cada llamada.
- [x] Extensión: `chrome.identity.launchWebAuthFlow` con Supabase; misma sesión que la web.
- [ ] Revisión de `seguridad` (RLS/filtros por usuario, secretos, permisos) antes de publicar.

### Fase 3 — Publicar gratis (1 sprint)
- [ ] Supabase: proyecto, Google como único proveedor, OAuth client en Google Cloud. (manual, ver docs/DESPLIEGUE.md)
- [x] Dockerfile, render.yaml, encabezado HF en README; CORS por `ALLOWED_ORIGINS`; la extensión pide permiso al dominio con `optional_host_permissions`. Falta solo crear el servicio (manual).
- [x] `resultados.yml` cron cada 10-30 min. `docs/DESPLIEGUE.md` paso a paso.

### Fase 4 — App móvil (1-2 sprints)
- [x] PWA: `manifest.webmanifest`, `sw.js`, íconos, botón "Instalar en el celular", prueba en Android.
- [ ] Capacitor/APK: aplazado por decisión del dueño (sin Play Store). La PWA es la app del celular.

### Fase 5 — Acertar más (continuo, siempre con backtest)
- [ ] Cuota de cierre y CLV por apuesta en Resultados.
- [ ] Bajas y alineaciones con peso en el modelo.
- [ ] Descanso entre partidos y competencias simultáneas.
- [ ] Segundo modelo (Elo por tiros) y promedio.

## Lo que falta en el equipo (ya cubierto o pendiente)
- Cubierto: producto, usuario, diseño, pronóstico, datos, backend, clientes, pruebas, seguridad, nube.
- Lo que la persona dueña debe hacer a mano: crear cuentas (Supabase, Google Cloud OAuth, Render/HF), pegar claves, cargar la extensión, aprobar gastos (Play Store).
- Pendiente de decidir: política de privacidad y borrado de cuenta (lo exige Google para OAuth en producción), y si se publica la extensión en la Chrome Web Store (USD 5 una vez).

## Cómo usar el equipo
- `/sprint` sin texto → el ejecutivo toma el siguiente ítem sin marcar.
- `/sprint Entrar con Google en la web` → objetivo concreto.
- Un agente solo: "usa el agente usuario-apostador para revisar la pantalla de veredicto".
