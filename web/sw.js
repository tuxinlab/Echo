/* Echo PWA service worker(T6): 仅满足"可安装"的最小实现.
   刻意不做离线缓存——本地后端模式离线无意义; 云端模式缓存会造成版本粘滞.
   一切请求直通网络, 与普通页面行为完全一致. */
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (e) => e.respondWith(fetch(e.request)));
