const CACHE_NAME = 'bili-monitor-v2';

self.addEventListener('install', event => {
    // 不再预缓存任何资源，避免缓存旧版本页面
    self.skipWaiting();
});

self.addEventListener('activate', event => {
    event.waitUntil(
        caches.keys().then(keys =>
            Promise.all(keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k)))
        )
    );
    self.clients.claim();
});

self.addEventListener('fetch', event => {
    const { request } = event;

    // HTML 页面：始终走网络，不缓存
    if (request.headers.get('accept')?.includes('text/html')) {
        event.respondWith(
            fetch(request).catch(() => caches.match(request))
        );
        return;
    }

    // API 请求：网络优先，失败回退缓存
    if (request.url.includes('/api/')) {
        event.respondWith(
            fetch(request)
                .then(resp => {
                    const clone = resp.clone();
                    caches.open(CACHE_NAME).then(cache => cache.put(request, clone));
                    return resp;
                })
                .catch(() => caches.match(request))
        );
        return;
    }

    // 其他静态资源：缓存优先
    event.respondWith(
        caches.match(request).then(cached => cached || fetch(request))
    );
});
