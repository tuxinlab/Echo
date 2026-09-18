/* WebSocket 推送通道: 触发器主动消息 + 原生通知(桌面壳/浏览器).
   T21: 另含浏览器离线推送(Web Push)的订阅开关——WS 全部离线时后端才用. */
import { $, toast } from "./dom.js";
import { api } from "./api.js";
import { INBOX_TITLE, state } from "./store.js";
import { loadSessions, switchSession } from "./ui/sessions.js";

function wsUrl() {
  return `${(state.backend || location.origin).replace(/^http/, "ws")}/ws` +
         (state.token ? `?token=${encodeURIComponent(state.token)}` : "");
}

export function connectWS() {
  if (state.ws) { try { state.ws.onclose = null; state.ws.close(); } catch {} }
  let ws;
  try { ws = new WebSocket(wsUrl()); } catch { scheduleReconnect(); return; }
  state.ws = ws;
  ws.onopen = () => { state.wsBackoff = 1000; $("#ws-dot").className = "dot on"; };
  ws.onmessage = (m) => {
    if (m.data === "ping") { ws.send("pong"); return; }
    if (m.data === "pong") return;
    let ev; try { ev = JSON.parse(m.data); } catch { return; }
    if (ev.type === "trigger" || ev.type === "task_due") onTrigger(ev);
  };
  ws.onclose = () => { $("#ws-dot").className = "dot off"; scheduleReconnect(); };
  ws.onerror = () => { try { ws.close(); } catch {} };
}

function scheduleReconnect() {
  setTimeout(connectWS, state.wsBackoff);
  state.wsBackoff = Math.min(state.wsBackoff * 2, 30000);
}

async function onTrigger(ev) {
  const title = `Echo · ${ev.name === "task_due" ? "待办提醒" : (ev.name || "提醒")}`;
  const body = (ev.reason ? `${ev.reason}：` : "") + (ev.content || "").slice(0, 140);
  notify(title, body);
  // 「Echo 提醒」会话已由后端落库: 刷新列表; 正在看就刷新消息
  loadSessions();
  if (state.sessionId) {
    const cur = state.sessions.find(s => s.id === state.sessionId);
    if (cur && cur.title === INBOX_TITLE) switchSession(state.sessionId);
  }
}

async function notify(title, body) {
  try {
    const t = window.__TAURI__;
    if (t?.notification?.notify) {  // 桌面壳: 系统原生通知
      await t.notification.notify({ title, body });
      return;
    }
  } catch {}
  try {
    if (!("Notification" in window)) return;
    if (Notification.permission === "default") await Notification.requestPermission();
    if (Notification.permission === "granted" && document.hidden) new Notification(title, { body });
  } catch {}
}

/* ---- T21 浏览器离线推送: 设置页开关 → 注册/注销 PushManager 订阅 ---- */

function b64ToUint8Array(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from([...raw].map((c) => c.charCodeAt(0)));
}

export async function toggleWebPush(btn) {
  try {
    if (window.__TAURI__) { toast("桌面壳走系统通知, 无需订阅", "ok"); return; }
    if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
      toast("此浏览器不支持 Web Push", "no"); return;
    }
    if (localStorage.getItem("echo_webpush") === "on") {  // 关闭: 注销订阅
      const reg = await navigator.serviceWorker.getRegistration();
      const sub = reg && await reg.pushManager.getSubscription();
      if (sub) {
        api("/push/unsubscribe", { method: "POST", body: JSON.stringify({ endpoint: sub.endpoint }) }).catch(() => {});
        await sub.unsubscribe().catch(() => {});
      }
      localStorage.removeItem("echo_webpush");
      btn.textContent = "未启用 · 点击开启";
      toast("已关闭本浏览器的离线推送", "ok");
      return;
    }
    const vapid = await api("/push/vapid").then(r => r.json());
    if (!vapid.enabled || !vapid.public_key) {
      toast("服务端未启用: config.yaml 开 webpush.enabled 并填 VAPID 密钥", "no"); return;
    }
    const perm = await Notification.requestPermission();
    if (perm !== "granted") { toast("未授予通知权限", "no"); return; }
    const reg = await navigator.serviceWorker.register("/sw.js")
      .catch(() => navigator.serviceWorker.getRegistration());
    const ready = reg || await navigator.serviceWorker.ready;
    const sub = await ready.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: b64ToUint8Array(vapid.public_key),
    });
    const j = sub.toJSON();
    await api("/push/subscribe", {
      method: "POST",
      body: JSON.stringify({ endpoint: j.endpoint, keys: j.keys }),
    });
    localStorage.setItem("echo_webpush", "on");
    btn.textContent = "已启用 · 点击关闭";
    toast("离线推送已开启: 浏览器全关也能收到主动消息", "ok");
  } catch (err) {
    toast(`✗ ${err.message}`, "no");
  }
}
