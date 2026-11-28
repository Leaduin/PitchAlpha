# Publicar Cuota Justa gratis (paso a paso)

Todo lo de esta guía usa planes gratuitos. No necesitas tarjeta de crédito en ningún paso.
Tiempo estimado: 40 minutos la primera vez.

Lo que vas a tener al final:
- La app en una dirección `https://...` (web + app del celular, la misma).
- Cuentas con **"Entrar con Google"** (Supabase). Mismo usuario en web, extensión y celular.
- Base de datos Postgres gratis (Supabase) con los datos de cada usuario.
- Resultados que se liquidan solos cada 20 minutos (GitHub Actions).

Orden: **1 Supabase → 2 Google → 3 servidor → 4 GitHub → 5 extensión → 6 celular**.

---

## 1. Supabase: base de datos y cuentas (gratis)

1. Entra a https://supabase.com y crea una cuenta (puedes usar tu Google).
2. **New project**: nombre `cuota-justa`, región `East US (North Virginia)` (la misma zona del servidor en Render; Render no tiene Sudamérica), inventa una contraseña de base de datos y **guárdala** (la necesitas en el paso 1.4).
3. Cuando termine de crear (1-2 min), ve a **Project Settings → API** y copia:
   - `Project URL` → será `SUPABASE_URL`
   - `anon public` key → será `SUPABASE_ANON_KEY` (es pública, va al navegador)
4. **Project Settings → Database → Connection string → Session pooler** (no "Direct", que es solo IPv6). Copia la URL, reemplaza `[YOUR-PASSWORD]` por la contraseña del paso 2 → será `DATABASE_URL`.
5. **Project Settings → API → JWT Settings**: si ves un campo **JWT Secret**, cópialo → `SUPABASE_JWT_SECRET`. Si tu proyecto usa "JWT Signing Keys" (ES256) no hace falta nada: déjalo vacío, el servidor descarga las claves públicas solo.
6. **Authentication → Providers**: desactiva **Email** (solo queremos Google). Deja Google para el paso 2.
7. **Authentication → URL Configuration**: lo llenas en el paso 3.5.

## 2. Google: botón "Entrar con Google" (gratis)

1. Entra a https://console.cloud.google.com → crea un proyecto `Cuota Justa`.
2. **APIs y servicios → Pantalla de consentimiento de OAuth** → tipo **Externo** → nombre `Cuota Justa`, tu correo de soporte, y en "Dominios autorizados" pon `supabase.co`. Guarda. Deja el estado en **"En prueba"** (gratis, hasta 100 usuarios; en "Usuarios de prueba" agrega tu Gmail y los de quien vaya a usarla). Publicarla para cualquiera exige una revisión de Google con política de privacidad: la página `/privacidad` de la app sirve para eso cuando quieras hacerlo.
3. **Credenciales → Crear credenciales → ID de cliente de OAuth** → tipo **Aplicación web**:
   - Orígenes autorizados de JavaScript: `https://TU-PROYECTO.supabase.co` y la dirección de tu app (paso 3).
   - URI de redirección autorizados: `https://TU-PROYECTO.supabase.co/auth/v1/callback`
   - Copia **ID de cliente** y **Secreto de cliente**.
4. Vuelve a Supabase → **Authentication → Providers → Google**: activa, pega ID y secreto, guarda.

## 3. Servidor: Hugging Face Spaces (recomendado) o Render

### Opción A: Hugging Face Spaces (gratis, 2 vCPU, 16 GB RAM, no se duerme si lo visitan)

1. Entra a https://huggingface.co → **New Space**: nombre `cuota-justa`, SDK **Docker**, visibilidad **Public** (los privados no sirven para la web). Déjalo vacío.
2. En **Settings → Variables and secrets** agrega (como *Secrets*):
   `LLM_API_KEY`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_JWT_SECRET` (si aplica), `DATABASE_URL`, `CRON_TOKEN` (inventa uno largo), `API_FOOTBALL_KEY` (opcional).
   Y como *Variables*: `LLM_PROVIDER=groq`, `DISABLE_BACKGROUND=1`, `ALLOWED_ORIGINS=https://TU-USUARIO-cuota-justa.hf.space`.
3. Sube el código. Desde la carpeta del proyecto:
   ```bash
   git remote add hf https://huggingface.co/spaces/TU-USUARIO/cuota-justa
   git push hf main
   ```
   (Te pide usuario y un *Access Token* de HF con permiso *write*: Settings → Access Tokens.) El `README.md` ya trae el encabezado `sdk: docker` / `app_port: 7860` que HF necesita. La construcción tarda 3-5 minutos.
4. Tu dirección queda así: `https://TU-USUARIO-cuota-justa.hf.space`. Prueba `https://.../api/health` → debe responder `{"ok":true,"db":"postgres"}`.
5. **Supabase → Authentication → URL Configuration**: `Site URL` = tu dirección; en **Redirect URLs** agrega `https://TU-USUARIO-cuota-justa.hf.space/**` y `http://localhost:8000/**`.

### Opción B: Render (gratis; se duerme a los 15 min sin visitas, tarda ~1 min en despertar)

1. https://render.com → **New → Blueprint** → conecta tu repo de GitHub. Lee `render.yaml` y crea el servicio.
2. En **Environment** pega las mismas variables del paso 3.2 (Render ya generó `CRON_TOKEN`; cópialo para GitHub).
3. Dirección: `https://cuota-justa.onrender.com`. Haz el paso 3.5 con esa dirección.

Nota para las dos opciones: el disco es temporal. Los datos de usuarios viven en Supabase (no se pierden); la caché de partidos (ESPN) se vuelve a bajar tras cada reinicio, así que la primera consulta de una liga tarda 1-2 minutos.

## 4. GitHub: pruebas y resultados automáticos (gratis)

1. En tu repo → **Settings → Secrets and variables → Actions → New repository secret**:
   - `APP_URL` = tu dirección (sin `/` al final)
   - `CRON_TOKEN` = el mismo valor que pusiste en el servidor
2. Pestaña **Actions**: habilita los workflows. `Pruebas` corre en cada push; `Resultados reales` corre cada 20 minutos (y mantiene despierto el servidor). Puedes lanzarlo a mano con **Run workflow** para probar.

## 5. Extensión de Chrome apuntando a la nube

1. `chrome://extensions` → **Modo de desarrollador** → **Cargar extensión sin empaquetar** → carpeta `extension` (si ya estaba, pulsa el botón de recargar).
2. Ícono del balón → **Dirección de la app**: pega tu `https://...` → **Conectar** (Chrome pide permiso para esa dirección; acepta).
3. Pulsa **Entrar con Google**. La primera vez falla con "redirección no permitida": abre "Si Entrar con Google falla" en el popup, copia la dirección `https://<id>.chromiumapp.org/` y agrégala en **Supabase → Authentication → URL Configuration → Redirect URLs**. Vuelve a intentar.
4. Entra a BetPlay: las etiquetas y el panel ahora guardan en tu cuenta.

## 6. La app en el celular (sin tienda, gratis)

1. Abre tu dirección `https://...` en el celular.
2. **Android (Chrome)**: menú de tres puntos → **Instalar aplicación**. **iPhone (Safari)**: Compartir → **Agregar a pantalla de inicio**.
3. Entra con Google: verás el mismo presupuesto y las mismas apuestas que en el computador y en la extensión.

---

## Probar que quedó bien

| Qué | Cómo | Debe pasar |
|---|---|---|
| Servidor vivo | `curl https://TU-APP/api/health` | `{"ok":true,"db":"postgres"}` |
| Cuentas activas | `curl https://TU-APP/api/status` | `"auth_enabled":true` |
| Login web | Abrir la app → Entrar con Google | Aparece tu nombre arriba a la derecha |
| Datos por usuario | Registrar una apuesta en la web → abrir en el celular | Aparece la misma apuesta |
| Cron | GitHub → Actions → Resultados reales → Run workflow | Paso verde con `HTTP 200` |

## Modo local (sin nada de lo anterior)

Sigue funcionando igual que siempre: `iniciar.bat`, sin cuentas, datos en `data.db`. Si quieres cuentas también en local, pega `SUPABASE_URL` y `SUPABASE_ANON_KEY` en tu `.env` (y `SUPABASE_JWT_SECRET` si aplica) y agrega `http://localhost:8000/**` en Redirect URLs de Supabase.
