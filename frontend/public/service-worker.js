// Makes Syntext installable as an app on phones and computers (2026-12-11).
//
// It caches nothing, on purpose. Every request goes to the network exactly
// as it would without this file, so a deploy is seen at once and nobody is
// ever served an old build or someone else's data from a cache. It also
// deletes any cache an older service worker may have left behind.
self.addEventListener('install', () => self.skipWaiting());

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

// Pages only: if the network is down, say so instead of the browser's error.
self.addEventListener('fetch', (event) => {
  if (event.request.mode !== 'navigate') return;
  event.respondWith(
    fetch(event.request).catch(() => new Response(
      '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">' +
      '<title>Syntext</title><body style="font-family:system-ui;padding:40px;text-align:center">' +
      '<h1 style="font-size:20px">Syntext can’t be reached</h1>' +
      '<p>Check your connection, then try again.</p></body>',
      { headers: { 'Content-Type': 'text/html; charset=utf-8' } }
    ))
  );
});
