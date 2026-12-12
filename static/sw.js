const CACHE_VERSION = 'v1';
const CACHE_NAME = `cursospro-${CACHE_VERSION}`;

const PRECACHE = [
  '/',
  '/static/style.css',
  '/static/manifest.json',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then(c => c.addAll(PRECACHE)).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then(keys =>
      Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  // Não guardar chamadas de login/áreas privadas
  const url = new URL(req.url);
  if (url.pathname.startsWith('/entrar') ||
      url.pathname.startsWith('/sala/') ||
      url.pathname.startsWith('/formador/')) {
    return; // network-only
  }

  event.respondWith(
    caches.match(req).then(cached => {
      const fetchPromise = fetch(req).then(resp => {
        if (resp.ok) {
          const copy = resp.clone();
          caches.open(CACHE_NAME).then(c => c.put(req, copy));
        }
        return resp;
      }).catch(() => cached); // se offline, usa cache
      return cached || fetchPromise;
    })
  );
});
