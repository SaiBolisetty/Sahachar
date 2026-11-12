// The service worker of the owner's app. Two jobs: keep the app's own files at hand so it
// opens at once, and show a reminder or the morning brief when the app is closed.
// It never keeps anything from /api: the owner's records stay on the server. (The page itself keeps the last
// copy of each screen on the owner's own phone for when there is no signal, and wipes it at log-out.)

const CACHE = "sahachar-v3";
const SHELL = ["/static/ui.css", "/static/common.js", "/static/i18n.js", "/static/chat.js", "/static/office.js",
  "/static/icons/icon-192.png"];
const OFFLINE = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sahachar</title><body style="font-family:system-ui;margin:0;display:grid;place-items:center;height:100vh;background:#F6F3EC;color:#1A1611">
<div style="text-align:center;padding:24px"><h2>No connection</h2><p>Internet ledu. Malli try cheyandi.</p>
<button onclick="location.reload()" style="font-size:16px;padding:10px 18px;border-radius:10px;border:0;background:#FFC21A;color:#1A1611;font-weight:700">Try again</button></div>`;

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  if (url.pathname.startsWith("/static/")) {
    // The newest file when online, the kept copy when not.
    event.respondWith(fetch(event.request).then((response) => {
      const copy = response.clone();
      caches.open(CACHE).then((cache) => cache.put(event.request, copy));
      return response;
    }).catch(() => caches.match(event.request)));
  } else if (event.request.mode === "navigate") {
    event.respondWith(fetch(event.request).catch(
      () => new Response(OFFLINE, { headers: { "Content-Type": "text/html; charset=utf-8" } })));
  }
});

self.addEventListener("push", (event) => {
  let note = {};
  try { note = event.data.json(); } catch { note = { body: event.data ? event.data.text() : "" }; }
  event.waitUntil(self.registration.showNotification(note.title || "Sahachar", {
    body: note.body || "", tag: note.tag || "note", renotify: true,
    icon: "/static/icons/icon-192.png", badge: "/static/icons/icon-192.png", data: { url: note.url || "/" },
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((open) => {
    for (const client of open) if ("focus" in client) return client.focus();
    return self.clients.openWindow(event.notification.data?.url || "/");
  }));
});
