// Puente entre BetPlay y la app Cuota Justa que corre en tu computador.
// Solo habla con localhost: no envía nada a ningún otro servidor.
const DEFAULTS = { server: "http://localhost:8000", bankroll: 500000, showList: true, enabled: true };

chrome.runtime.onInstalled.addListener(async () => {
  const cur = await chrome.storage.sync.get(DEFAULTS);
  await chrome.storage.sync.set(cur);
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    const { server } = await chrome.storage.sync.get(DEFAULTS);
    const base = String(server || DEFAULTS.server).replace(/\/+$/, "");
    if (!/^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(base)) {
      sendResponse({ ok: false, error: "La dirección de Cuota Justa debe ser http://localhost:PUERTO" });
      return;
    }
    try {
      const r = await fetch(base + msg.path, {
        method: msg.method || "GET",
        headers: { "Content-Type": "application/json" },
        body: msg.body ? JSON.stringify(msg.body) : undefined,
      });
      const data = await r.json().catch(() => ({}));
      sendResponse(r.ok ? { ok: true, data } : { ok: false, error: data.detail || `Error ${r.status}` });
    } catch (e) {
      sendResponse({ ok: false, offline: true, error: "No encuentro Cuota Justa. Ábrela con iniciar.bat y recarga BetPlay." });
    }
  })();
  return true; // respuesta asíncrona
});
