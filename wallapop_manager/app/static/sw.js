const CACHE_NAME = "wp-mgr-v2-16-1";
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (e) => {
  if (e.request.method !== "GET" || e.request.url.includes("/api/")) return;
  e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
});

self.addEventListener("push", (e) => {
  let data = { title: "Wallapop Manager", body: "Tienes un nuevo mensaje", url: "./", conv_id: "" };
  try {
    if (e.data) data = { ...data, ...e.data.json() };
  } catch (_) {}

  const tasks = [
    self.registration.showNotification(data.title, {
      body: data.body,
      icon: "./static/app-icon.png?v=2.10.4",
      badge: "./static/badge-w.png?v=2.0.0",
      tag: data.conv_id ? `wp-chat-${data.conv_id}` : `wp-mgr-${Date.now()}`,
      renotify: true,
      silent: false,
      vibrate: [150, 80, 150],
      data: { url: data.url || "./", conv_id: data.conv_id || "" },
    }),
  ];

  if (typeof data.badge_count === "number" && self.navigator && "setAppBadge" in self.navigator) {
    tasks.push(
      (data.badge_count > 0
        ? self.navigator.setAppBadge(data.badge_count)
        : self.navigator.clearAppBadge()
      ).catch(() => {})
    );
  }

  e.waitUntil(Promise.all(tasks));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const payload = e.notification.data || {};
  const convId = payload.conv_id || "";
  const targetUrl = payload.url || (convId ? `./?conv=${encodeURIComponent(convId)}` : "./");

  e.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if ("focus" in client) {
          if (convId) {
            client.postMessage({ type: "OPEN_CHAT", conv_id: convId });
          }
          return client.focus();
        }
      }
      if (self.clients.openWindow) return self.clients.openWindow(targetUrl);
    })
  );
});
