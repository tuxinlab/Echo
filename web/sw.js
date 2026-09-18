/* Echo PWA service worker(T6): 可安装 + 接住 POST 分享载荷.
   刻意不做离线缓存——本地后端模式离线无意义; 云端模式缓存会造成版本粘滞.
   正常请求一律直通网络; 唯一拦截 /share.html 的 POST:
   Web Share Target 的文件载荷只能由 SW 的 formData() 读出,
   暂存 Cache 后 303 转回 share.html?shared=1 由页面取走上传. */
const SHARE_CACHE = "echo-share";

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

/* T21 离线推送: 浏览器全关时, 后端经 VAPID 推系统通知(无在线 WS 才发, 不会双重打扰).
   点通知回到 Echo; tag 去重避免同类消息刷屏. */
self.addEventListener("push", (e) => {
  let data = {};
  try { data = e.data.json(); } catch (_) { data = { body: (e.data && e.data.text()) || "" }; }
  e.waitUntil(self.registration.showNotification(data.title || "Echo", {
    body: data.body || "",
    icon: "/assets/icon-192.png",
    tag: data.tag || "echo",
    renotify: false,
    data: { url: data.url || "/index.html" },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || "/index.html";
  e.waitUntil(clients.matchAll({ type: "window", includeUncontrolled: true }).then((list) => {
    for (const c of list) if ("focus" in c) { c.navigate?.(url); return c.focus(); }
    return clients.openWindow(url);
  }));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method === "POST" && url.pathname === "/share.html") {
    e.respondWith((async () => {
      try {
        const form = await e.request.formData();
        const files = [];
        const cache = await caches.open(SHARE_CACHE);
        await cache.delete("share-payload");  // 只保留最新一次分享
        for (const f of form.getAll("files")) {
          if (!(f instanceof File)) continue;
          const key = `share-file-${Date.now()}-${Math.random().toString(36).slice(2)}`;
          await cache.put(key, new Response(await f.arrayBuffer(), {
            headers: { "content-type": f.type || "application/octet-stream" },
          }));
          files.push({ key, name: f.name || "file", mime: f.type || "application/octet-stream" });
        }
        await cache.put("share-payload", new Response(JSON.stringify({
          title: form.get("title") || "",
          text: form.get("text") || "",
          url: form.get("url") || "",
          files,
        })));
        return Response.redirect("/share.html?shared=1", 303);
      } catch (err) {
        return Response.redirect("/share.html?shared=0", 303);
      }
    })());
    return;
  }
  e.respondWith(fetch(e.request));
});
