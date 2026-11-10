const DEFAULTS = { server: "http://localhost:8000", bankroll: 500000, showList: true, enabled: true };
const $ = id => document.getElementById(id);

function check() {
  chrome.runtime.sendMessage({ path: "/api/status" }, r => {
    const ok = r && r.ok;
    $("dot").className = "dot " + (ok ? "on" : "off");
    $("stx").textContent = ok ? "Conectada a Cuota Justa" : "Cuota Justa no está abierta. Ábrela con iniciar.bat.";
  });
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

$("bankroll").addEventListener("change", e => { const v = parseFloat(e.target.value); if (v > 0) save({ bankroll: v }); });
$("server").addEventListener("change", e => save({ server: e.target.value.trim() || DEFAULTS.server }));
$("enabled").addEventListener("change", e => save({ enabled: e.target.checked }));
$("showList").addEventListener("change", e => save({ showList: e.target.checked }));
$("betplay").onclick = () => chrome.tabs.create({ url: "https://betplay.com.co/apuestas" });
$("app").onclick = () => chrome.storage.sync.get(DEFAULTS, s => chrome.tabs.create({ url: s.server }));
