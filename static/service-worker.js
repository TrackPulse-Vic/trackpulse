// Shows an offline page when there's no signal. Nothing personal is saved.
const CACHE_NAME = 'trackpulse-offline-1'
const OFFLINE_PAGE = '/static/offline.html'

self.addEventListener('install', event => {
    event.waitUntil(caches.open(CACHE_NAME)
        .then(cache => cache.add(new Request(OFFLINE_PAGE, { cache: 'reload' })))
        .then(() => self.skipWaiting()))
})

self.addEventListener('activate', event => {
    event.waitUntil(caches.keys()
        .then(keys => Promise.all(keys.filter(key => key !== CACHE_NAME).map(key => caches.delete(key))))
        .then(() => self.clients.claim()))
})

self.addEventListener('fetch', event => {
    // only opening pages, everything else goes straight through
    if (event.request.mode !== 'navigate' || event.request.method !== 'GET') return
    event.respondWith(fetch(event.request).catch(() => caches.match(OFFLINE_PAGE)))
})
