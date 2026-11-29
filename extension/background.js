// Puente entre BetPlay y la app PitchAlpha (en tu computador o publicada en la nube).
// Solo habla con la dirección que configuraste en el popup. Nunca envía nada a BetPlay.
const DEFAULTS = { server: "https://cuota-justa-dfav.onrender.com", bankroll: 500000, showList: true, enabled: true };

chrome.runtime.onInstalled.addListener(async () => {
  const cur = await chrome.storage.sync.get(DEFAULTS);
  // Antes la dirección por defecto era tu computador; ahora es la nube (funciona con el PC apagado)
  if (/^http:\/\/(localhost|127\.0\.0\.1):8000\/?$/.test(cur.server || "")) cur.server = DEFAULTS.server;
  await chrome.storage.sync.set(cur);
});

// ------------------------------------------------------------ servidor
async function serverBase() {
  const { server } = await chrome.storage.sync.get(DEFAULTS);
  const base = String(server || DEFAULTS.server).replace(/\/+$/, "");
  if (/^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(base)) return base;
  if (/^https:\/\/[^/]+$/.test(base)) {
    const ok = await chrome.permissions.contains({ origins: [base + "/*"] });
    if (ok) return base;
    throw new Error("Falta permitir la dirección de PitchAlpha: ábrela en el ícono del balón y pulsa Conectar.");
  }
  throw new Error("La dirección de PitchAlpha debe ser http://localhost:PUERTO o https://...");
}

// ------------------------------------------------------------ sesión (Supabase, solo Google)
async function getSession() {
  const { session } = await chrome.storage.local.get("session");
  return session || null;
}

async function supabaseInfo(base) {
  const r = await fetch(base + "/api/status");
  const s = await r.json();
  if (!s.auth_enabled || !s.supabase_url) throw new Error("Este servidor de PitchAlpha no tiene cuentas activadas.");
  return { url: s.supabase_url.replace(/\/+$/, ""), anon: s.supabase_anon_key };
}

async function refreshIfNeeded(base, session) {
  if (!session) return null;
  if (Date.now() / 1000 < (session.expires_at || 0) - 60) return session;
  try {
    const { url, anon } = await supabaseInfo(base);
    const r = await fetch(`${url}/auth/v1/token?grant_type=refresh_token`, {
      method: "POST", headers: { "Content-Type": "application/json", apikey: anon },
      body: JSON.stringify({ refresh_token: session.refresh_token }),
    });
    if (!r.ok) throw new Error("refresh " + r.status);
    const d = await r.json();
    const next = { access_token: d.access_token, refresh_token: d.refresh_token, expires_at: Math.floor(Date.now() / 1000) + (d.expires_in || 3600), user: session.user };
    await chrome.storage.local.set({ session: next });
    return next;
  } catch (e) {
    await chrome.storage.local.remove("session");
    return null;
  }
}

async function login() {
  const base = await serverBase();
  const { url } = await supabaseInfo(base);
  const redirect = chrome.identity.getRedirectURL();
  const auth = `${url}/auth/v1/authorize?provider=google&redirect_to=${encodeURIComponent(redirect)}&prompt=select_account`;
  const result = await chrome.identity.launchWebAuthFlow({ url: auth, interactive: true });
  const frag = new URL(result).hash.replace(/^#/, "");
  const q = new URLSearchParams(frag.includes("access_token") ? frag : new URL(result).search.slice(1));
  const access = q.get("access_token"), refresh = q.get("refresh_token");
  if (!access) throw new Error(q.get("error_description") || "Google no devolvió una sesión. Revisa que la dirección de redirección esté permitida en Supabase.");
  const session = { access_token: access, refresh_token: refresh, expires_at: Math.floor(Date.now() / 1000) + parseInt(q.get("expires_in") || "3600", 10) };
  await chrome.storage.local.set({ session });
  const me = await apiFetch(base, "/api/me", "GET", undefined, session);
  session.user = me.data?.user || null;
  await chrome.storage.local.set({ session });
  const bankroll = me.data?.settings?.bankroll;
  if (bankroll > 0) await chrome.storage.sync.set({ bankroll });
  return session.user;
}

async function logout() {
  await chrome.storage.local.remove("session");
}

// ------------------------------------------------------------ peticiones a la app
async function apiFetch(base, path, method = "GET", body, session) {
  const headers = { "Content-Type": "application/json" };
  if (session?.access_token) headers.Authorization = "Bearer " + session.access_token;
  const r = await fetch(base + path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  const data = await r.json().catch(() => ({}));
  return r.ok ? { ok: true, data } : { ok: false, status: r.status, error: data.detail || `Error ${r.status}` };
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    try {
      if (msg.type === "login") { const user = await login(); return sendResponse({ ok: true, user }); }
      if (msg.type === "logout") { await logout(); return sendResponse({ ok: true }); }
      if (msg.type === "session") { const s = await getSession(); return sendResponse({ ok: true, user: s?.user || null }); }
      if (msg.type === "redirect-url") return sendResponse({ ok: true, url: chrome.identity.getRedirectURL() });

      const base = await serverBase();
      const session = await refreshIfNeeded(base, await getSession());
      const res = await apiFetch(base, msg.path, msg.method || "GET", msg.body, session);
      if (!res.ok && res.status === 401 && session) {
        res.error = "Tu sesión venció. Vuelve a entrar con Google desde el ícono del balón.";
      }
      sendResponse(res);
    } catch (e) {
      const offline = e instanceof TypeError; // fetch falló: servidor apagado
      sendResponse({ ok: false, offline, error: offline ? "No encuentro PitchAlpha. Ábrela con iniciar.bat (o revisa la dirección en el ícono del balón) y recarga BetPlay." : String(e.message || e) });
    }
  })();
  return true; // respuesta asíncrona
});
