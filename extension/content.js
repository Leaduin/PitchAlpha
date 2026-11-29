// PitchAlpha para BetPlay
// Lee las cuotas que ya ves en pantalla, le pregunta a la app PitchAlpha (en la nube o en tu computador)
// y muestra a quién apostar. Nunca hace clic en apuestas ni toca tu cuenta.
(() => {
  if (window.__cuotaJusta) return;
  window.__cuotaJusta = true;

  const DEFAULTS = { server: "https://cuota-justa-dfav.onrender.com", bankroll: 500000, showList: true, enabled: true };
  const S = { settings: { ...DEFAULTS }, cache: new Map(), inflight: new Set(), eventSig: null, eventData: null,
              mc: null, minimized: false, offline: false };

  // ------------------------------------------------------------ utilidades
  const money = n => "$" + Math.round(n || 0).toLocaleString("es-CO");
  const pct = p => Math.round((p || 0) * 100) + "%";
  const odd = n => (n == null ? "—" : Number(n).toFixed(2));
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = s => parseFloat(String(s).replace(",", "."));
  const lines = el => (el.innerText || "").split("\n").map(x => x.trim()).filter(Boolean);
  const isOurs = n => n && n.nodeType === 1 && (n.closest?.("cj-badge") || n.id === "cj-panel-host");

  // Etiqueta aislada en Shadow DOM: los estilos de BetPlay no la alcanzan
  const BADGE_CSS = `
    :host{all:initial}
    .b{display:inline-flex;align-items:center;gap:6px;white-space:nowrap;padding:3px 9px 3px 3px;border-radius:7px;cursor:pointer;
       font:800 11px/1.2 "Segoe UI",Arial,sans-serif;letter-spacing:.02em;box-shadow:0 3px 10px rgba(0,0,0,.35)}
    .t{font:900 10px/1 Arial,sans-serif;letter-spacing:.08em;padding:2px 5px;border-radius:4px}
    .go{background:#D6FF3D;color:#06120D}.go .t{background:#06120D;color:#D6FF3D}
    .no{background:#0D1D16;color:#E9F5EC;border:1px solid #2A4A3A}.no .t{background:#1F3A2D;color:#D6FF3D}
    .b:hover{filter:brightness(1.1)}`;
  function makeBadge(kind, text, title) {
    const host = document.createElement("cj-badge");
    host.className = "cj-badge";
    host.title = title;
    host.style.cssText = "position:absolute !important;left:50% !important;top:0 !important;transform:translate(-50%,calc(-100% - 4px)) !important;" +
      "z-index:6 !important;display:block !important;margin:0 !important;padding:0 !important;border:0 !important;background:none !important;width:auto !important;height:auto !important";
    host.attachShadow({ mode: "open" }).innerHTML = `<style>${BADGE_CSS}</style><span class="b ${kind}"><span class="t">PA</span>${text}</span>`;
    return host;
  }

  function api(path, method = "GET", body) {
    return new Promise(resolve => {
      try {
        chrome.runtime.sendMessage({ path, method, body }, r => {
          if (chrome.runtime.lastError) return resolve({ ok: false, error: chrome.runtime.lastError.message });
          resolve(r || { ok: false, error: "Sin respuesta" });
        });
      } catch (e) { resolve({ ok: false, error: String(e) }); }
    });
  }

  // ------------------------------------------- partidos 1X2 en cualquier lista
  function isLiveCard(el) {
    const card = el.closest('[class*="event-item"], [class*="match-card"], a[href*="event"]') || el.parentElement;
    const t = card ? card.innerText || "" : "";
    return /en vivo|\b\d{1,3}['’]/i.test(t);
  }

  function findGroups() {
    const seen = new Set(), groups = [];
    const buttons = [...document.querySelectorAll('button[class*="outcome"]')].filter(b => !isOurs(b));
    for (const b of buttons) {
      let el = b.parentElement, grp = null;
      for (let i = 0; i < 6 && el; i++, el = el.parentElement) {
        const n = el.querySelectorAll('button[class*="outcome"]').length;
        if (n >= 3) { if (n === 3) grp = el; break; }
      }
      if (!grp || seen.has(grp)) continue;
      seen.add(grp);
      // En la página de un partido, solo el mercado "Resultado Final"
      const sub = grp.closest(".KambiBC-bet-offer-subcategory");
      if (sub && lines(sub)[0]?.toLowerCase() !== "resultado final") continue;
      const btns = [...grp.querySelectorAll('button[class*="outcome"]')];
      const p = btns.map(lines);
      if (p.some(x => x.length < 2) || !/^(empate|x)$/i.test(p[1][0])) continue;
      const odds = p.map(x => num(x[x.length - 1]));
      if (odds.some(o => !(o > 1))) continue;
      if (/^[12]$/.test(p[0][0])) continue; // sin nombres de equipos
      groups.push({ el: grp, btns, home: p[0][0], away: p[2][0], live: isLiveCard(grp),
                    odds: { "1": odds[0], "X": odds[1], "2": odds[2] } });
    }
    return groups;
  }

  const keyOf = g => `${g.home}|${g.away}|${g.odds["1"]}|${g.odds.X}|${g.odds["2"]}`;

  function clearDecor(g) {
    g.btns.forEach(b => b.classList.remove("cj-value"));
    const old = g.el.__cjBadge;
    if (old && old.isConnected) old.remove();
    g.el.__cjBadge = null;
  }

  function decorate(g, r) {
    clearDecor(g);
    if (!r || !r.ok || g.live) return;
    const v = r.verdict;
    const pr = r.probs || {};
    const probsTxt = `${pct(pr["1"])} / ${pct(pr.X)} / ${pct(pr["2"])}`;
    let badge;
    if (v.status === "apostar") {
      badge = makeBadge("go", `Apostar ${esc(money(v.stake))}`,
        `PitchAlpha: ${v.name} a ${odd(v.odds)} · apuesta ${money(v.stake)}\n` +
        `Pinnacle (la casa más precisa) le da ${Math.round(v.p_ours * 100)} de cada 100; BetPlay supone ${Math.round(v.p_book * 100)}: paga de más.\n` +
        `${r.pick.title} · Local/Empate/Visitante: ${probsTxt}\nToca para ver el análisis completo.`);
      const idx = { "1": 0, "X": 1, "2": 2 }[v.market];
      if (idx != null) g.btns[idx]?.classList.add("cj-value");
    } else if (v.reason === "sin_referencia") {
      badge = makeBadge("no", "Solo pronóstico",
        `PitchAlpha: ${r.pick.title}. Local/Empate/Visitante: ${probsTxt}\nPara esta liga no tenemos la cuota de Pinnacle para comparar, así que no te recomendamos apostar.\nToca para ver el análisis completo.`);
    } else {
      badge = makeBadge("no", "No apostar",
        `PitchAlpha: ninguna cuota paga lo suficiente.\n${r.pick.title} · Local/Empate/Visitante: ${probsTxt}\nToca para ver el análisis completo.`);
    }
    if (getComputedStyle(g.el).position === "static") g.el.style.position = "relative";
    badge.addEventListener("click", e => {
      e.preventDefault(); e.stopPropagation();
      openFullAnalysis({ home: g.home, away: g.away, o: g.odds });
    }, true);
    g.el.appendChild(badge); // flota encima de los botones, dentro de la tarjeta (no se recorta)
    g.el.__cjBadge = badge;
  }

  async function scanLists() {
    if (!S.settings.showList) return;
    const groups = findGroups(), todo = [];
    for (const g of groups) {
      const k = keyOf(g);
      if (S.cache.has(k)) {
        if (!g.el.__cjBadge || !g.el.__cjBadge.isConnected || g.el.__cjKey !== k) { decorate(g, S.cache.get(k)); g.el.__cjKey = k; }
      } else if (!S.inflight.has(k) && !g.live) {
        S.inflight.add(k);
        todo.push({ g, k });
      }
    }
    for (let i = 0; i < todo.length; i += 20) {
      const chunk = todo.slice(i, i + 20);
      const res = await api("/api/quick-batch", "POST", {
        bankroll: S.settings.bankroll,
        items: chunk.map(({ g, k }) => ({ key: k, home: g.home, away: g.away, odds: g.odds })),
      });
      chunk.forEach(({ k }) => S.inflight.delete(k));
      if (!res.ok) { S.offline = !!res.offline; renderOfflineHint(res.error); return; }
      S.offline = false;
      res.data.forEach(r => S.cache.set(r.key, r));
    }
    // Decorar todas las apariciones (un mismo partido puede salir en destacados y en la lista)
    for (const g of groups) {
      const k = keyOf(g);
      if (S.cache.has(k) && g.el.isConnected && g.el.__cjKey !== k) { decorate(g, S.cache.get(k)); g.el.__cjKey = k; }
    }
  }

  // ------------------------------------------------- página de un partido
  const isEventPage = () => /#\/?event\/\d+/.test(location.hash);

  function extractEvent() {
    const subs = [...document.querySelectorAll(".KambiBC-bet-offer-subcategory")];
    if (!subs.length) return null;
    const o = {}, seen = new Set();
    let home = null, away = null;
    for (const sub of subs) {
      const t = (lines(sub)[0] || "").toLowerCase();
      const b = [...sub.querySelectorAll(".KambiBC-betty-outcome")].map(lines);
      const N = p => num(p[p.length - 1]);
      if (t === "resultado final" && !seen.has(1) && b.length === 3) {
        seen.add(1); home = b[0][0]; away = b[2][0]; o["1"] = N(b[0]); o.X = N(b[1]); o["2"] = N(b[2]);
      } else if (t.startsWith("total de goles") && !seen.has(2)) {
        b.forEach(p => { if (p.length >= 3 && /^2[.,]5$/.test(p[1])) { o[/^m[aá]s/i.test(p[0]) ? "OVER_2.5" : "UNDER_2.5"] = N(p); seen.add(2); } });
      } else if (t.startsWith("doble oportunidad") && !seen.has(3)) {
        seen.add(3); b.forEach(p => { if (p[0] === "1X" || p[0] === "X2") o[p[0]] = N(p); });
      } else if (t.startsWith("ambos equipos marcar") && !seen.has(4)) {
        seen.add(4); b.forEach(p => { if (/^s[ií]$/i.test(p[0])) o.BTTS_SI = N(p); if (/^no$/i.test(p[0])) o.BTTS_NO = N(p); });
      }
    }
    if (!home) return null;
    const m = (document.body.innerText || "").match(/Inicio:\s*([^\n]+)/);
    return { home, away, o, start: m ? m[1].trim() : null };
  }

  async function scanEvent() {
    if (!isEventPage()) { removePanel(); S.eventSig = null; return; }
    const ev = extractEvent();
    if (!ev) return;
    const sig = JSON.stringify(ev);
    if (sig === S.eventSig) return;
    S.eventSig = sig; S.mc = null;
    renderPanel({ loading: true, ev });
    const r = await api("/api/quick", "POST", { home: ev.home, away: ev.away, odds: ev.o, start: ev.start, save: true, bankroll: S.settings.bankroll });
    if (sig !== S.eventSig) return;
    if (!r.ok) { renderPanel({ error: r.error, offline: r.offline, ev }); return; }
    S.eventData = { ...r.data, ev };
    renderPanel(S.eventData);
    if (r.data.ok) {
      const q = new URLSearchParams({ league: r.data.league, home: r.data.home, away: r.data.away });
      const mc = await api("/api/match-center?" + q);
      if (sig === S.eventSig && mc.ok) { S.mc = mc.data; renderPanel(S.eventData); }
    }
  }

  // ------------------------------------------------------------ panel
  let host = null, root = null;
  function ensurePanel() {
    if (host && host.isConnected) return;
    host = document.createElement("div");
    host.id = "cj-panel-host";
    host.style.cssText = "position:fixed;right:18px;bottom:18px;z-index:2147483000;";
    root = host.attachShadow({ mode: "open" });
    document.documentElement.appendChild(host);
  }
  function removePanel() { if (host) { host.remove(); host = null; root = null; } }

  const PANEL_CSS = `
    :host{all:initial}
    *{box-sizing:border-box}
    .p{width:360px;max-width:calc(100vw - 24px);max-height:calc(100vh - 40px);overflow:auto;background:#06120D;color:#F1F7F2;
       border:1px solid #1F3A2D;border-radius:16px;box-shadow:0 24px 60px rgba(0,0,0,.55),0 0 0 1px rgba(214,255,61,.08);
       font:14px/1.45 "Segoe UI",Arial,sans-serif}
    .hd{display:flex;align-items:center;gap:8px;padding:10px 12px;border-bottom:1px solid #1F3A2D;
        background:repeating-linear-gradient(90deg,#0B3D27 0 40px,#0E4A30 40px 80px);border-radius:16px 16px 0 0}
    .brand{font:900 14px/1 "Segoe UI",Arial;letter-spacing:.08em;text-transform:uppercase}
    .brand i{color:#D6FF3D}
    .ball{width:18px;height:18px;border-radius:50%;background:#fff;box-shadow:inset 0 0 0 2px #06120D;position:relative}
    .ball:after{content:"";position:absolute;left:5px;top:5px;width:8px;height:8px;background:#06120D;clip-path:polygon(50% 0,100% 38%,82% 100%,18% 100%,0 38%)}
    .x{margin-left:auto;background:none;border:0;color:#C3D3C8;cursor:pointer;font-size:18px;line-height:1;padding:2px 6px;border-radius:6px}
    .x:hover{color:#D6FF3D;background:rgba(255,255,255,.06)}
    .bd{padding:14px}
    .teams{display:grid;grid-template-columns:1fr auto 1fr;align-items:center;gap:8px;text-align:center}
    .tm{display:flex;flex-direction:column;align-items:center;gap:6px;font:800 13px/1.15 "Segoe UI",Arial;text-transform:uppercase;letter-spacing:.02em}
    .tm img{width:40px;height:40px;object-fit:contain;filter:drop-shadow(0 3px 5px rgba(0,0,0,.5))}
    .vs{font:900 italic 20px/1 "Segoe UI",Arial;color:#D6FF3D}
    .lg{text-align:center;color:#83998B;font-size:11px;letter-spacing:.1em;text-transform:uppercase;margin:8px 0 12px}
    .v{border-radius:12px;padding:12px 14px;margin-bottom:10px}
    .v.go{background:repeating-linear-gradient(90deg,#0B3D27 0 50px,#0E4A30 50px 100px);border:1px solid rgba(214,255,61,.45);box-shadow:0 0 24px -8px rgba(214,255,61,.5)}
    .v.no{background:#12271E;border:1px solid #1F3A2D}
    .eb{font:800 11px/1 "Segoe UI",Arial;letter-spacing:.14em;text-transform:uppercase;color:#D6FF3D;margin-bottom:6px}
    .big{font:900 22px/1.1 "Segoe UI",Arial;text-transform:uppercase;letter-spacing:.01em}
    .big b{color:#D6FF3D}
    .amt{display:flex;align-items:baseline;gap:10px;margin-top:8px}
    .amt .m{font:900 28px/1 "Segoe UI",Arial;color:#D6FF3D}
    .amt small{color:#C3D3C8;font-size:12px}
    .ex{color:#C3D3C8;font-size:13px;margin:8px 0 0}
    .ex b{color:#fff}
    .row{display:flex;align-items:center;gap:8px;padding:8px 0;border-top:1px solid #173025;font-size:13px}
    .row .k{color:#83998B;font:800 11px/1 "Segoe UI",Arial;letter-spacing:.1em;text-transform:uppercase;min-width:82px}
    .bar{display:flex;height:10px;border-radius:5px;overflow:hidden;flex:1}
    .bar i{display:block;height:100%}
    .miss{background:#3A1713;color:#FF8E80;border-radius:8px;padding:8px 10px;font-size:12.5px;margin-top:6px}
    .ok{background:#0E3022;color:#3EE08A;border-radius:8px;padding:8px 10px;font-size:12.5px;margin-top:6px}
    .muted{color:#83998B;font-size:12px}
    .btns{display:flex;gap:8px;margin-top:12px}
    .b{flex:1;border:0;border-radius:10px;padding:10px 8px;cursor:pointer;font:900 12.5px/1 "Segoe UI",Arial;letter-spacing:.06em;text-transform:uppercase}
    .b.pri{background:#D6FF3D;color:#06120D}
    .b.sec{background:transparent;color:#F1F7F2;border:1px solid #1F3A2D}
    .b:hover{filter:brightness(1.08)}
    .reg{display:flex;gap:6px;margin-top:10px}
    .reg input{flex:1;background:#12271E;border:1px solid #1F3A2D;color:#fff;border-radius:8px;padding:8px 10px;font:700 14px "Segoe UI",Arial}
    .sk{height:12px;border-radius:4px;background:linear-gradient(90deg,#173025,#1F3A2D,#173025);background-size:200% 100%;animation:sh 1.2s infinite;margin:8px 0}
    @keyframes sh{to{background-position:-200% 0}}
    .pill{display:flex;align-items:center;gap:8px;background:#06120D;color:#F1F7F2;border:1px solid rgba(214,255,61,.5);border-radius:999px;
          padding:8px 14px 8px 10px;cursor:pointer;font:900 12.5px/1 "Segoe UI",Arial;letter-spacing:.05em;text-transform:uppercase;box-shadow:0 12px 30px rgba(0,0,0,.5)}
    .pill b{color:#D6FF3D}
    .warn{font-size:11.5px;color:#83998B;margin-top:10px;line-height:1.35}
  `;

  function renderPanel(d) {
    ensurePanel();
    const shell = inner => `<style>${PANEL_CSS}</style>${inner}`;
    if (S.minimized && !d.loading) {
      const label = d.ok && d.verdict ? (d.verdict.status === "apostar" ? `Apostar: <b>${esc(d.verdict.name.replace(/^Gana /, ""))}</b>` : d.verdict.reason === "sin_referencia" ? `<b>${esc(d.pick.title)}</b>` : "Sin valor: <b>no apostar</b>") : "PitchAlpha";
      root.innerHTML = shell(`<div class="pill" id="open"><span class="ball"></span>${label}</div>`);
      root.getElementById("open").onclick = () => { S.minimized = false; chrome.storage.local.set({ minimized: false }); renderPanel(d); };
      return;
    }
    const head = `<div class="hd"><span class="ball"></span><span class="brand">Pitch<i>Alpha</i></span><button class="x" id="min" title="Minimizar">–</button></div>`;
    let body = "";
    if (d.loading) {
      body = `<div class="bd"><div class="eb">Analizando</div><div class="big">${esc(d.ev.home)} vs ${esc(d.ev.away)}</div><div class="sk"></div><div class="sk" style="width:70%"></div><div class="sk" style="width:85%"></div></div>`;
    } else if (d.error) {
      body = `<div class="bd"><div class="eb">${d.offline ? "Sin conexión" : "Error"}</div><p class="ex">${esc(d.error)}</p></div>`;
    } else if (!d.ok) {
      body = `<div class="bd"><div class="eb">No disponible</div><div class="big" style="font-size:17px">${esc(d.ev.home)} vs ${esc(d.ev.away)}</div><p class="ex">${esc(d.message || "Todavía no analizamos esta liga.")}</p></div>`;
    } else {
      const v = d.verdict, pr = d.probs;
      const logo = (u, alt) => u ? `<img src="${esc(u)}" alt="" onerror="this.remove()">` : "";
      let verdict;
      if (v.status === "apostar") {
        verdict = `<div class="v go"><div class="eb">Veredicto</div><div class="big">Apuesta a <b>${esc(v.name)}</b></div>
          <div class="amt"><span class="m">${money(v.stake)}</span><small>cuota ${odd(v.odds)} · ${(v.pct_bankroll * 100).toFixed(1)}% de tu presupuesto<br>Si aciertas recibes ${money(v.stake * v.odds)}</small></div>
          <p class="ex">Pinnacle, la casa más precisa, le da <b>${Math.round(v.p_ours * 100)} de cada 100</b> (cuota justa ${odd(v.fair_odds)}); la cuota de BetPlay supone ${Math.round(v.p_book * 100)}: paga de más.</p></div>`;
      } else if (v.status === "no_apostar" && v.reason === "sin_referencia") {
        verdict = `<div class="v no"><div class="eb">Solo pronóstico</div><div class="big">${esc(d.pick.title)}</div>
          <p class="ex">Para esta liga no tenemos la cuota de Pinnacle para comparar. Nuestro modelo solo no le ha ganado al mercado en las pruebas, así que no te recomendamos apostar aquí.</p></div>`;
      } else if (v.status === "no_apostar") {
        verdict = `<div class="v no"><div class="eb">Veredicto</div><div class="big">Mejor no apostar</div>
          <p class="ex">Ninguna cuota paga lo suficiente. Lo más cercano: <b>${esc(v.closest)}</b> a ${odd(v.odds)}; valdría la pena desde <b>${odd(v.min_odds)}</b>.</p></div>`;
      } else {
        verdict = `<div class="v no"><div class="eb">Pronóstico</div><div class="big">${esc(d.pick.title)}</div></div>`;
      }
      const H = "#3EE08A", D = "#4C6A5B", A = "#7FA8FF";
      const probs = `<div class="row"><span class="k">Lo más probable</span><span><b>${esc(d.pick.title)}</b></span></div>
        <div class="row"><span class="k">${pct(pr["1"])} · ${pct(pr.X)} · ${pct(pr["2"])}</span>
          <div class="bar"><i style="width:${pr["1"] * 100}%;background:${H}"></i><i style="width:${pr.X * 100}%;background:${D}"></i><i style="width:${pr["2"] * 100}%;background:${A}"></i></div></div>`;
      let lu = `<div class="row"><span class="k">Alineaciones</span><span class="muted">Buscando…</span></div>`;
      if (S.mc) {
        if (S.mc.confirmed) {
          const miss = [...(S.mc.missing.home || []).map(p => `${p.name} (${esc(d.home_name)})`), ...(S.mc.missing.away || []).map(p => `${p.name} (${esc(d.away_name)})`)];
          lu = `<div class="row" style="display:block"><span class="k">Alineaciones confirmadas</span>${miss.length
            ? `<div class="miss">No juegan: ${miss.map(esc).join(", ")}</div>` : `<div class="ok">Juegan sus titulares de siempre</div>`}</div>`;
        } else {
          lu = `<div class="row"><span class="k">Alineaciones</span><span class="muted">Aún no confirmadas · revisa ~1 hora antes</span></div>`;
        }
        if (S.mc.status?.state === "in") lu += `<div class="row"><span class="k">En vivo</span><span><b>${esc(S.mc.status.hg)} – ${esc(S.mc.status.ag)}</b> · ${esc(S.mc.status.clock)} · el pronóstico es de antes del partido</span></div>`;
      }
      const btns = `<div class="btns"><button class="b pri" id="full">Análisis completo</button>${v.status === "apostar" ? `<button class="b sec" id="bet">Ya aposté</button>` : ""}</div>
        <div id="regbox"></div>
        <p class="warn">La cuota marcada en verde en BetPlay es la que conviene. PitchAlpha no apuesta por ti; una apuesta con valor también se puede perder.</p>`;
      body = `<div class="bd"><div class="teams"><div class="tm">${logo(d.home_logo)}${esc(d.home_name)}</div><span class="vs">VS</span><div class="tm">${logo(d.away_logo)}${esc(d.away_name)}</div></div>
        <div class="lg">${esc(d.league_name)}${d.ev?.start ? " · " + esc(d.ev.start) : ""}</div>${verdict}${probs}${lu}${btns}</div>`;
    }
    root.innerHTML = shell(`<div class="p">${head}${body}</div>`);
    root.getElementById("min").onclick = () => { S.minimized = true; chrome.storage.local.set({ minimized: true }); renderPanel(d); };
    const full = root.getElementById("full");
    if (full) full.onclick = () => openFullAnalysis(d.ev);
    const bet = root.getElementById("bet");
    if (bet) bet.onclick = () => {
      const v = d.verdict, box = root.getElementById("regbox");
      box.innerHTML = `<div class="reg"><input id="st" type="number" min="0" step="1000" value="${Math.round(v.stake)}" aria-label="Monto apostado"><button class="b pri" id="ok" style="flex:0 0 auto;padding:10px 14px">Registrar</button></div>`;
      root.getElementById("ok").onclick = async () => {
        const stake = parseFloat(root.getElementById("st").value);
        if (!(stake > 0)) return;
        const r = await api("/api/bets", "POST", { match: `${d.home_name} vs ${d.away_name}`, market: v.name, odds: v.odds, stake,
          model_prob: v.p_ours, edge: v.p_ours * v.odds - 1, market_code: v.market, prediction_id: d.prediction_id || null });
        box.innerHTML = `<p class="${r.ok ? "ok" : "miss"}">${r.ok ? "Apuesta registrada. Se marcará ganada o perdida sola al terminar el partido." : esc(r.error)}</p>`;
      };
    };
  }

  function openFullAnalysis(ev) {
    const base = String(S.settings.server || DEFAULTS.server).replace(/\/+$/, "");
    window.open(base + "/#bp=" + encodeURIComponent(JSON.stringify(ev)), "cuotajusta");
  }

  let hintShown = false;
  function renderOfflineHint(msg) {
    if (hintShown || isEventPage()) return;
    hintShown = true;
    ensurePanel();
    root.innerHTML = `<style>${PANEL_CSS}</style><div class="pill" id="h"><span class="ball"></span>${esc(msg || "PitchAlpha sin conexión")}</div>`;
    root.getElementById("h").onclick = () => { removePanel(); hintShown = false; };
  }

  // -------------------------------------------------------- ciclo principal
  // Limitador (no "debounce"): BetPlay cambia contadores cada segundo y un debounce nunca dispararía
  let timer = null, running = false, again = false;
  function schedule(ms = 700) {
    if (timer) return;
    timer = setTimeout(() => { timer = null; run(); }, ms);
  }
  async function run() {
    if (running) { again = true; return; }
    running = true;
    try {
      if (!S.settings.enabled) { removePanel(); document.querySelectorAll(".cj-badge").forEach(b => b.remove()); return; }
      try { await scanEvent(); } catch (e) { console.warn("[PitchAlpha]", e); }
      try { await scanLists(); } catch (e) { console.warn("[PitchAlpha]", e); }
    } finally {
      running = false;
      if (again) { again = false; schedule(); }
    }
  }

  new MutationObserver(muts => {
    if (muts.every(m => isOurs(m.target) || [...m.addedNodes].every(isOurs))) return;
    schedule();
  }).observe(document.body, { childList: true, subtree: true });
  addEventListener("hashchange", () => schedule(300));
  setInterval(() => schedule(0), 5000); // respaldo por si BetPlay cambia de página sin avisar

  chrome.storage.sync.get(DEFAULTS, s => {
    S.settings = { ...DEFAULTS, ...s };
    chrome.storage.local.get({ minimized: false }, l => { S.minimized = !!l.minimized; schedule(200); });
  });
  chrome.storage.onChanged.addListener((ch, area) => {
    if (area !== "sync") return;
    Object.keys(ch).forEach(k => { S.settings[k] = ch[k].newValue; });
    S.cache.clear(); S.eventSig = null; hintShown = false;
    document.querySelectorAll(".cj-badge").forEach(b => b.remove());
    document.querySelectorAll(".cj-value").forEach(b => b.classList.remove("cj-value"));
    schedule(100);
  });
})();
