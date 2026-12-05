/* KickoffIVA service worker — instalable + apertura rápida offline.
   Estrategia: network-first para todo (los datos tributarios deben ser
   frescos); caché solo como respaldo de la última visita. */
const CACHE = "kickoffiva-v5"; // v5: purga copias de errores cacheadas por v4
const SHELL = ["/", "/app"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);

  // El API nunca se cachea: los datos del cierre deben venir del servidor.
  if (url.pathname.startsWith("/api/")) return;

  if (e.request.mode === "navigate") {
    e.respondWith(
      fetch(e.request)
        .then((res) => {
          // Solo respuestas 2xx: un 404/500 no debe pisar la copia buena
          if (res.ok) {
            const copia = res.clone();
            caches.open(CACHE).then((c) => c.put(e.request, copia));
          }
          return res;
        })
        .catch(() => caches.match(e.request).then((r) => r || caches.match("/"))),
    );
    return;
  }

  if (e.request.method === "GET" && url.origin === self.location.origin) {
    e.respondWith(
      caches.match(e.request).then((cached) => {
        const red = fetch(e.request).then((res) => {
          if (res.ok) {
            const copia = res.clone();
            caches.open(CACHE).then((c) => c.put(e.request, copia));
          }
          return res;
        });
        return cached || red;
      }),
    );
  }
});
