// Квізика переїхала на cluckh.github.io/phys-kpkb-kvizyka/.
// Цей воркер замінює старий: чистить його кеш і знімає себе, щоб телефони
// не показували стару копію гри зі старої адреси.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith('kvizyka-')).map((k) => caches.delete(k))))
      .then(() => self.registration.unregister())
      .then(() => self.clients.matchAll({ type: 'window' }))
      .then((cs) => cs.forEach((c) => c.navigate(c.url)))
  );
});
