// v2 — cosmic. Bump CACHE on every update so phones pick up the new version.
const CACHE = 'destiny-v2';
const ASSETS = [
  './',
  './index.html',
  './manifest.json',
  './favicon.png',
  './icon-192.png',
  './icon-512.png',
  './icon-maskable-512.png',
  './apple-touch-icon.png'
];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(ASSETS)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

function put(req, res) {
  if (res && res.ok) {
    const copy = res.clone();
    caches.open(CACHE).then((c) => c.put(req, copy));
  }
  return res;
}

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);

  // sub-apps (erudyt/, igry/, pikantno/, vgadai/…) have their own workers — never touch them
  const scopePath = new URL(self.registration.scope).pathname;
  if (url.origin === location.origin && url.pathname.startsWith(scopePath) &&
      url.pathname.slice(scopePath.length).includes('/')) return;

  // the page itself: network first, so new versions arrive straight away
  if (req.mode === 'navigate') {
    e.respondWith(
      fetch(req).then((res) => put(req, res))
        .catch(() => caches.match(req).then((r) => r || caches.match('./index.html')))
    );
    return;
  }

  if (url.origin === location.origin) {
    e.respondWith(caches.match(req).then((c) => c || fetch(req).then((res) => put(req, res))));
  } else {
    // Google Fonts etc.: network first, cache as offline fallback
    e.respondWith(fetch(req).then((res) => put(req, res)).catch(() => caches.match(req)));
  }
});
