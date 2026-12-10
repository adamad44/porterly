// Bump VERSION on every deploy so clients refresh the cached app shell.
const VERSION = "shell-v9";
const CACHE = "assistant-" + VERSION;
const SHELL = ["./", "index.html", "app.css", "app.js", "voice.js", "tabs.css", "tabs.js", "manifest.webmanifest",
  "vendor/leaflet/leaflet.css", "vendor/leaflet/leaflet.js",
  "icons/apple-touch-icon.png", "icons/icon-192.png", "icons/icon.svg"];
const abs = (p) => new URL(p, self.registration.scope).href;
const SCOPE_PATH = () => new URL(self.registration.scope).pathname;

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    await cache.addAll(SHELL.map((p) => new Request(abs(p), { cache: "reload" })));
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const k of await caches.keys()) {
      if (k.startsWith("assistant-") && k !== CACHE) await caches.delete(k);
    }
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return;
  if (!url.pathname.startsWith(SCOPE_PATH())) return;

  if (req.mode === "navigate") {
    event.respondWith((async () => {
      try {
        return await fetch(req);
      } catch (e) {
        const cached = await caches.match(abs("index.html"));
        return cached || Response.error();
      }
    })());
    return;
  }

  event.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const cached = await cache.match(req);
    const refresh = fetch(req).then((res) => {
      if (res.ok) cache.put(req, res.clone());
      return res;
    });
    if (cached) {
      refresh.catch(() => {});
      return cached;
    }
    return refresh;
  })());
});

self.addEventListener("message", (event) => {
  if (event.data === "skipWaiting") self.skipWaiting();
});

const validReminder = id => typeof id === "string" && /^[1-9]\d{0,18}$/.test(id);

self.addEventListener("push", (event) => {
  let data;
  try { data = event.data?.json(); } catch { /* Show a generic notification. */ }
  const id = validReminder(data?.reminder) ? data.reminder : null;
  const body = id ? "A reminder is due." : data?.test === true ? "Notifications are working." : "Open Assistant.";
  event.waitUntil(self.registration.showNotification("Assistant", {
    body, icon: abs("icons/icon-192.png"), data: {reminder: id},
    ...(id ? {tag: `reminder-${id}`} : {}),
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const id = event.notification.data?.reminder;
  const target = abs(validReminder(id) ? `./#reminder=${id}` : "./");
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({type: "window", includeUncontrolled: true});
    for (const client of windows) {
      if (!client.url.startsWith(self.registration.scope)) continue;
      try {
        const app = client.url === target ? client : await client.navigate(target);
        if (app) { await app.focus(); return; }
      } catch { /* Fall back to opening the app. */ }
    }
    await self.clients.openWindow(target);
  })());
});
