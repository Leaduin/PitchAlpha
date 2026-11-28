// Service worker de Cuota Justa (PWA).
// Guarda solo la "cáscara" (página, manifest, íconos, fuentes). Nunca guarda /api/*:
// las cuotas y veredictos siempre vienen frescos del servidor.
const VERSION = "cj-v2";
const SHELL = ["/", "/manifest.webmanifest", "/static/icons/icon-192.png", "/static/icons/icon-512.png"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(VERSION).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== VERSION).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET") return;
  if (url.origin === location.origin && (url.pathname.startsWith("/api/") || url.pathname === "/sw.js")) return;

  // Página principal: red primero (para recibir versiones nuevas), caché si no hay conexión
  if (url.origin === location.origin && (url.pathname === "/" || url.pathname === "/index.html")) {
    e.respondWith(fetch(e.request, {cache: "no-cache"}).then(r => { caches.open(VERSION).then(c => c.put("/", r.clone())); return r; })
      .catch(() => caches.match("/")));
    return;
  }
  // Escudos, íconos, fuentes: caché primero, luego red
  if (url.pathname.startsWith("/img/") || url.pathname.startsWith("/static/") || url.hostname.includes("gstatic") || url.hostname.includes("googleapis")) {
    e.respondWith(caches.match(e.request).then(hit => hit || fetch(e.request).then(r => {
      if (r.ok) caches.open(VERSION).then(c => c.put(e.request, r.clone()));
      return r;
    }).catch(() => hit)));
  }
});
