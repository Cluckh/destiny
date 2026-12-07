// Service worker полегшеного Sofa Remote: scope /destiny/sofa/. Код пульта лежить у ../handyman/,
// його теж кешуємо, щоб пульт відкривався при поганому інтернеті. Network-first.
const CACHE = 'sofa-lite-v1';
const ASSETS = ['./', './index.html', './manifest.json', './icon-192.png', './apple-touch-icon.png',
  '../handyman/app.js', '../handyman/link.js', '../handyman/pad.js', '../handyman/tabs/general.js',
  '../handyman/tabs/brante.js', '../handyman/mqtt.min.js'];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(ASSETS)).catch(() => {}).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith('sofa-') && k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET' || new URL(req.url).origin !== location.origin) return;
  e.respondWith(
    fetch(req).then((res) => {
      if (res && res.ok) {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(req, copy));
      }
      return res;
    }).catch(() => caches.match(req, { ignoreSearch: true }).then((r) => r || (req.mode === 'navigate' ? caches.match('./index.html') : undefined)))
  );
});
