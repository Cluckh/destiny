// Окремий service worker для пульта: scope /destiny/handyman/ вужчий за кореневий,
// тож сторінки пульта обслуговує саме він. Network-first: оновлення видно одразу,
// кеш — щоб пульт відкривався навіть при поганому інтернеті.
const CACHE = 'handyman-v1';
const ASSETS = ['./', './index.html', './app.js', './link.js', './pad.js', './tabs/general.js', './tabs/brante.js',
  './mqtt.min.js', './manifest.json', './icon-192.png', './apple-touch-icon.png'];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(ASSETS)).catch(() => {}).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith('handyman-') && k !== CACHE).map((k) => caches.delete(k))))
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
