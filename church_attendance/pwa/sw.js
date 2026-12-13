// Service worker: بيخزّن شكل التطبيق (الواجهة) عشان يفتح من غير نت. بيانات الـ API مبتتخزنش هنا.
const V = '__V__';
const CACHE = 'church-app-' + V;
const SHELL = [
  '/app/',
  '/app/app.js?v=' + V,
  '/app/style.css?v=' + V,
  '/app/manifest.webmanifest',
  '/app/icons/icon-192.png',
  '/app/icons/icon-512.png',
  '/app/icons/apple-touch-icon.png',
];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith('church-app-') && k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== location.origin || !url.pathname.startsWith('/app/')) return; // الـ API و الصور مبنلمسهاش

  if (req.mode === 'navigate') {
    // الصفحة: النت الأول (عشان التحديثات توصل)، ولو مفيش نت من الكاش
    e.respondWith(
      fetch(req).then((res) => {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put('/app/', copy));
        return res;
      }).catch(() => caches.match('/app/'))
    );
    return;
  }
  e.respondWith(caches.match(req).then((hit) => hit || fetch(req)));
});

// ---------------- إشعارات الموبايل ----------------
self.addEventListener('push', (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (err) { d = { body: e.data ? e.data.text() : '' }; }
  e.waitUntil(self.registration.showNotification(d.title || 'تنبيه جديد', {
    body: d.body || '',
    icon: '/app/icons/icon-192.png',
    badge: '/app/icons/icon-192.png',
    dir: 'rtl',
    lang: 'ar',
    tag: d.tag || 'church-note',
    data: { url: d.url || '/app/#notes' },
  }));
});

self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || '/app/';
  e.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((list) => {
      for (const c of list) {
        if (c.url.includes('/app/') && 'focus' in c) { c.focus(); if ('navigate' in c) c.navigate(url); return undefined; }
      }
      return self.clients.openWindow(url);
    })
  );
});
