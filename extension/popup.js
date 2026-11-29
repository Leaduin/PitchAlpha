const DEFAULTS = { server: "https://cuota-justa-dfav.onrender.com", bankroll: 500000, showList: true, enabled: true };
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const G_SVG = `<svg viewBox="0 0 48 48" aria-hidden="true"><path fill="#EA4335" d="M24 9.5c3.5 0 6.6 1.2 9.1 3.6l6.8-6.8C35.8 2.4 30.3 0 24 0 14.6 0 6.5 5.4 2.6 13.3l7.9 6.1C12.4 13.6 17.7 9.5 24 9.5z"/><path fill="#4285F4" d="M46.5 24.5c0-1.6-.1-3.1-.4-4.5H24v8.5h12.7c-.5 2.9-2.2 5.4-4.7 7.1l7.6 5.9c4.4-4.1 6.9-10.1 6.9-17z"/><path fill="#FBBC05" d="M10.5 28.6A14.5 14.5 0 0 1 9.7 24c0-1.6.3-3.2.8-4.6l-7.9-6.1A24 24 0 0 0 0 24c0 3.9.9 7.5 2.6 10.7l7.9-6.1z"/><path fill="#34A853" d="M24 48c6.5 0 11.9-2.1 15.9-5.8l-7.6-5.9c-2.1 1.4-4.9 2.3-8.3 2.3-6.3 0-11.6-4.1-13.5-9.9l-7.9 6.1C6.5 42.6 14.6 48 24 48z"/></svg>`;
const send = msg => new Promise(res => chrome.runtime.sendMessage(msg, r => res(r || { ok: false, error: chrome.runtime.lastError?.message })));

let status = null;
async function check() {
  const r = await send({ path: "/api/status" });
  status = r.ok ? r.data : null;
  $("dot").className = "dot " + (r.ok ? "on" : "off");
  $("stx").textContent = r.ok ? `Conectada a PitchAlpha${status.auth_enabled ? "" : " (sin cuentas, modo local)"}` : (r.error || "No pude hablar con PitchAlpha. Revisa tu internet o la dirección.");
  renderAccount();
}

async function renderAccount() {
  const box = $("acct-box");
  if (!status?.auth_enabled) { box.innerHTML = ""; return; }
  const s = await send({ type: "session" });
  const u = s.user;
  if (u) {
    const pic = u.avatar ? `<img src="${esc(u.avatar)}" alt="" referrerpolicy="no-referrer">` : `<span class="ini">${esc((u.name || u.email || "?")[0].toUpperCase())}</span>`;
    box.innerHTML = `<div class="acct">${pic}<div class="who"><b>${esc(u.name || "")}</b><small>${esc(u.email || "")}</small></div><button id="logout">Salir</button></div>`;
    $("logout").onclick = async () => { await send({ type: "logout" }); renderAccount(); };
  } else {
    box.innerHTML = `<button class="b g" id="login">${G_SVG}Entrar con Google</button><p class="muted" style="margin-top:6px">Con tu cuenta, lo que registras aquí se ve igual en la web y en el celular.</p>`;
    $("login").onclick = async () => {
      $("login").disabled = true; $("err").textContent = "";
      const r = await send({ type: "login" });
      if (!r.ok) $("err").textContent = r.error || "No se pudo entrar";
      else { const s = await chrome.storage.sync.get(DEFAULTS); $("bankroll").value = s.bankroll; }
      renderAccount();
    };
  }
}

let t = null;
function save(patch) {
  chrome.storage.sync.set(patch, () => {
    $("saved").textContent = "Guardado";
    clearTimeout(t); t = setTimeout(() => ($("saved").textContent = ""), 1200);
    if ("server" in patch) check();
  });
}

chrome.storage.sync.get(DEFAULTS, s => {
  $("bankroll").value = s.bankroll;
  $("server").value = s.server;
  $("enabled").checked = !!s.enabled;
  $("showList").checked = !!s.showList;
  check();
});
send({ type: "redirect-url" }).then(r => { if (r.ok) $("redir").textContent = r.url; });

$("bankroll").addEventListener("change", async e => {
  const v = parseFloat(e.target.value);
  if (!(v > 0)) return;
  save({ bankroll: v });
  const s = await send({ type: "session" });
  if (s.user) send({ path: "/api/me/settings", method: "PUT", body: { bankroll: v } });
});
$("connect").onclick = async () => {
  $("err").textContent = "";
  const base = ($("server").value.trim() || DEFAULTS.server).replace(/\/+$/, "");
  if (/^https:\/\/[^/]+$/.test(base)) {
    const ok = await chrome.permissions.request({ origins: [base + "/*"] });
    if (!ok) { $("err").textContent = "Sin permiso no puedo hablar con esa dirección."; return; }
  } else if (!/^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?$/.test(base)) {
    $("err").textContent = "Usa http://localhost:8000 o la dirección https de tu app publicada."; return;
  }
  $("server").value = base;
  save({ server: base });
};
$("server").addEventListener("keydown", e => { if (e.key === "Enter") $("connect").click(); });
$("enabled").addEventListener("change", e => save({ enabled: e.target.checked }));
$("showList").addEventListener("change", e => save({ showList: e.target.checked }));
$("betplay").onclick = () => chrome.tabs.create({ url: "https://betplay.com.co/apuestas" });
$("app").onclick = () => chrome.storage.sync.get(DEFAULTS, s => chrome.tabs.create({ url: s.server }));
