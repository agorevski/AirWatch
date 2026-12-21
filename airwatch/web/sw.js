// Only handle launching the dashboard. Never cache or intercept live requests,
// tiles, or assets; the offline screen is part of the worker itself.
self.addEventListener('fetch', event => {
  const { request } = event;
  const url = new URL(request.url);
  if (request.mode !== 'navigate' || request.method !== 'GET' ||
      url.origin !== self.location.origin || url.pathname !== '/') return;
  event.respondWith(fetch(request, { cache: 'no-store' }).catch(() => new Response(`<!doctype html>
    <html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>AirWatch · Offline</title>
    <style>
      body { background:#071c32; color:#edf8ff; margin:12vh 8%; font:1rem/1.6 system-ui }
      h1,a { color:#5ce4ff }
      a { display:inline-block; border:1px solid; padding:.7rem 1rem; border-radius:.7rem }
    </style>
    <main><h1>AirWatch · Offline</h1>
    <p>Unable to reach AirWatch. Reconnect to view current traffic and detections.</p>
    <a href="/">Try again</a></main></html>`, {
    headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' }
  })));
});
