/* WebSocket 推送通道: 触发器主动消息 + 原生通知(桌面壳/浏览器). */
import { $ } from "./dom.js";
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
