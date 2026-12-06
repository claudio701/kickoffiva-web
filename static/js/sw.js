/* Service worker de KickoffIVA: la app abre rápido y muestra algo aunque no haya señal.
   - Páginas: primero la red; si no hay red, la última copia guardada; si no hay copia, la página "sin conexión".
   - CSS, JS e imágenes: copia guardada y se actualiza en segundo plano.
   - Nunca se guardan respuestas de /api/ (datos personales, sesiones) ni de Mi IVA.
   - Nunca se guarda la página de confirmar la firma (/firma/confirmar) ni ninguna dirección que traiga un token
     (?t=): el enlace del correo no puede quedar copiado en el teléfono. */
// Al cambiarla, todos los celulares borran su copia vieja. v5: borra lo que la v4 pudo guardar de /firma/confirmar?t=…
// La página de la petición (/firma) existe y es voluntaria; no va en BASICOS a propósito: firmar necesita conexión.
// v6 (06-12-2026): widget de Kiko, el asistente con IA, y el dibujo de Kidzalito con nombre propio (kidzalito-grande.jpg).
const VERSION = 'kio-v6';
const BASICOS = ['/', '/curso', '/offline', '/static/css/landing.css', '/static/css/portada.css',
  '/static/js/sitio.js', '/static/js/portada.js', '/static/js/kiko-widget.js', '/static/icons/logo.svg',
  '/static/img/kidzalito-grande.jpg', '/static/icons/icono-192.png'];

// Direcciones que nunca se guardan ni se sirven desde la copia: la página de confirmar la firma y todo lo que lleve ?t=
const conToken = url => /^\/firma\/confirmar(\/|$)/.test(url.pathname) || url.searchParams.has('t');

self.addEventListener('install', e => {
  e.waitUntil(caches.open(VERSION).then(c => c.addAll(BASICOS)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== VERSION).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', e => {
  const r = e.request, url = new URL(r.url);
  if (r.method !== 'GET' || url.origin !== location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/webhook/')) return;
  // Mi IVA nunca se guarda (datos personales), pero sin red muestra la página «sin conexión» y no la del navegador.
  // Lo mismo la página de confirmar la firma y cualquier dirección con token: siempre de la red, nunca a la copia.
  if (url.pathname.startsWith('/mi-iva') || conToken(url)) {
    if (r.mode === 'navigate') e.respondWith(fetch(r).catch(() => caches.match('/offline')));
    return;
  }

  if (r.mode === 'navigate') {
    e.respondWith(fetch(r).then(resp => {
      if (resp.ok) { const copia = resp.clone(); caches.open(VERSION).then(c => c.put(r, copia)); }
      return resp;
    }).catch(() => caches.match(r).then(m => m || caches.match('/offline'))));
    return;
  }
  if (url.pathname.startsWith('/static/')) {
    e.respondWith(caches.match(r).then(m => {
      const red = fetch(r).then(resp => {
        if (resp.ok) {
          const copia = resp.clone();
          caches.open(VERSION).then(c => c.put(r, copia).then(() => purgarViejos(c, url.pathname, r.url)));
        }
        return resp;
      }).catch(() => m);
      return m || red;
    }));
  }
});

// Cada despliegue cambia el ?v= de cada archivo. Al guardar la copia nueva se borran las del mismo archivo con
// otro ?v=, para que el caché no crezca sin límite entre despliegues (el nombre VERSION no cambia en cada uno).
function purgarViejos(cache, pathname, actual) {
  return cache.keys().then(reqs => Promise.all(reqs.map(req => {
    try {
      if (new URL(req.url).pathname === pathname && req.url !== actual) return cache.delete(req);
    } catch (e) { /* una URL rara no detiene la limpieza */ }
    return null;
  })));
}
