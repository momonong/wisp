/* Wisp's notification worker does not cache pages, API responses or credentials. */
self.addEventListener('install', event => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

self.addEventListener('push', event => {
  let id;
  try { id = event.data?.json()?.id; } catch { /* An unreadable notice still has a generic notification. */ }
  const tag = typeof id === 'string' && /^[A-Za-z0-9_-]{32}$/.test(id) ? `wisp-case-${id}` : 'wisp-case';
  event.waitUntil(self.registration.showNotification('Wisp', {
    body: '有案件等待你確認。',
    icon: new URL('assets/wisp-icon-192.png', self.registration.scope).href,
    tag,
    renotify: false,
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil((async () => {
    const scope = new URL(self.registration.scope);
    const clients = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const active = clients.find(client => {
      const url = new URL(client.url);
      return url.origin === scope.origin && url.pathname.startsWith(scope.pathname);
    });
    if (active) await active.focus();
    else await self.clients.openWindow(scope.href);
  })());
});
