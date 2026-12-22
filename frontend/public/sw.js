const CACHE_NAME = 'bandhsetu-shell-v2';
const SHELL_ASSETS = [
  '/',
  '/pwa-192x192.png',
  '/pwa-512x512.png',
  '/bandhsetu-emblem.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_ASSETS)).catch(() => undefined)
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;

  const url = new URL(request.url);
  // Never cache API calls, manifest, or cross-origin backend requests
  if (url.origin !== self.location.origin || url.pathname.startsWith('/api/') || url.pathname === '/manifest.webmanifest') {
    return;
  }

  // Network-first for HTML navigation so Vercel deployments are always fresh
  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request).catch(() => caches.match('/'))
    );
    return;
  }

  // Cache-first with network fallback for static assets
  event.respondWith(
    caches.match(request).then((cached) => cached || fetch(request))
  );
});
