/* WebSocket 推送通道: 触发器主动消息 + 原生通知(桌面壳/浏览器).
   T21: 另含浏览器离线推送(Web Push)的订阅开关——WS 全部离线时后端才用. */
import { $, esc, toast } from "./dom.js";
import { api } from "./api.js";
import { t } from "./i18n.js";
import { state } from "./store.js";
import { refreshChanged, reconcile } from "./live.js";
import { reminderArrived } from "./ui/reminders.js";
import { setWsStatus } from "./ui/health.js";

function wsUrl() {
  return `${(state.backend || location.origin).replace(/^http/, "ws")}/ws` +
         (state.token ? `?token=${encodeURIComponent(state.token)}` : "");
}

/* 服务端每 30s 发一个 "ping"(ws.py 的 HEARTBEAT_SECONDS)。连接半开时(笔记本睡眠、
   换网络、代理悄悄掐掉 TCP)readyState 会一直停在 OPEN, 服务端 send 也只是写进缓冲区 ——
   两边都不报错, 只有"多久没听到任何动静"能发现它。 */
const HEARTBEAT_MS = 30000;
const LIVENESS_MS = HEARTBEAT_MS * 2 + 5000;   // 连着两个心跳都没到就判死
let lastBeat = 0;
let livenessTimer = 0;

function armLiveness(ws) {
  clearTimeout(livenessTimer);
  lastBeat = Date.now();
  livenessTimer = setTimeout(() => {
    if (state.ws === ws && ws.readyState === WebSocket.OPEN) { try { ws.close(); } catch {} }
  }, LIVENESS_MS);
}

/* 丢掉当前连接立刻重来(绕开退避): 用于网络恢复、以及从睡眠里回来。 */
function forceReconnect() {
  clearTimeout(state.wsTimer);
  const old = state.ws;
  state.ws = null;
  if (old) { try { old.onclose = null; old.close(); } catch {} }
  state.wsBackoff = 1000;
  connectWS();
}

/* 本次页面生命周期里 WS 是否成功连上过。必须放模块级: 放进 connectWS() 的话每次重连都
   新建 socket、重新算"首次", 而 onopen 一个 socket 只触发一次 —— 对账分支就成了永远
   走不到的死代码(掉线期间别处新增的会话, 重连后列表里一直没有)。 */
let everOpened = false;

export function connectWS() {
  // 已经连着或正在连就别再开一条。注意顺序: 判断之前绝不能先 clearTimeout ——
  // 否则"握手卡在 CONNECTING + 一次重入的 connectWS"会把唯一还挂着的重试定时器取消掉,
  // 之后既不报错也不再重连, 通知通道就这样静默死掉。
  if (state.ws && state.ws.readyState < 2) return;
  clearTimeout(state.wsTimer);
  if (state.ws) { try { state.ws.onclose = null; state.ws.close(); } catch {} }
  let ws;
  try { ws = new WebSocket(wsUrl()); } catch { scheduleReconnect(); return; }
  state.ws = ws;
  /* 握手可能永远既不成功也不报错(认证代理吞掉 Upgrade、网关半死), readyState 会一直停在 1,
     连 visibilitychange 的"还活着"判断都会被骗过去。给 10 秒, 到点没开就主动掐掉走重连。 */
  const watchdog = setTimeout(() => {
    if (ws.readyState !== WebSocket.OPEN) { try { ws.close(); } catch {} }
  }, 10000);
  ws.onopen = () => {
    clearTimeout(watchdog); state.wsBackoff = 1000;
    if (state.ws === ws) armLiveness(ws);
    setWsStatus(true);
    // 断线期间(睡眠/换网)错过的数据变更: 重连后把看得见的视图对一遍账。
    // 首次连上不对账: boot() 自己拉过数据; 启动时后端还没拉到的情况由探活恢复(health.js)兜
    if (everOpened) reconcile();
    everOpened = true;
  };
  ws.onmessage = (m) => {
    if (state.ws === ws) armLiveness(ws);   // 任何服务端流量都算"还活着"
    if (m.data === "ping") { ws.send("pong"); return; }
    if (m.data === "pong") return;
    let ev; try { ev = JSON.parse(m.data); } catch { return; }
    if (ev.type === "trigger" || ev.type === "task_due") onTrigger(ev);
    else if (ev.type === "change") refreshChanged(ev.kinds || []);   // 表写入广播(T44)
    else if (ev.type === "config") onConfigChanged();               // 配置热更新(T51: AI 捏猫/多端改配置)
  };
  ws.onclose = () => {
    clearTimeout(watchdog); clearTimeout(livenessTimer);
    setWsStatus(false); scheduleReconnect();
  };
  ws.onerror = () => { try { ws.close(); } catch {} };
}

function scheduleReconnect() {
  clearTimeout(state.wsTimer);
  state.wsTimer = setTimeout(connectWS, state.wsBackoff);
  state.wsBackoff = Math.min(state.wsBackoff * 2, 30000);
}

/* 系统报"网络回来了": 旧 socket 大概率已经半开, 别等心跳超时才发现。 */
window.addEventListener("online", forceReconnect);

/* 锁屏/切后台回来时 socket 常已半死(要等服务端下一次 ping 才发现): 主动重连,
   否则绿点挂着但 trigger 全丢。判据是"最后一次听到动静", 不是 readyState ——
   半开的连接看起来完全正常, 用 readyState 判断会永远以为它还活着。 */
document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  const ws = state.ws;
  if (ws && ws.readyState === WebSocket.OPEN && Date.now() - lastBeat < HEARTBEAT_MS * 2) return;
  forceReconnect();
});

// 后端 trigger 的 name 是内部标识(自定义触发器用它当标题会露钥匙), 映射成人话
const TRIGGER_LABEL = {
  task_due: "reminders.taskDue", event_due: "reminders.eventDue",
  intention_revival: "reminders.intentionRevival", morning_brief: "reminders.morningBrief",
  evening_review: "reminders.eveningReview", daily_plan: "reminders.dailyPlan",
};

/* ---- T49 壳的平台感知静音: 全屏忙(D3D 游戏/F11 视频)或输密码时不弹横幅和系统通知 ----
   检测在 Rust 壳(fullscreen.rs / privacy.rs 广播 pet-fullscreen / pet-privacy),
   静音决策在本页(ADR-012: 壳只报事实, 不做打扰决策)。提醒照常入「提醒」会话,
   reminderArrived 的未读点照常走 —— 只是当下不抢眼球, 回来看得到。 */
let fsMuted = false, pwMuted = false;
if (window.__TAURI__) {
  try {
    window.__TAURI__.event.listen("pet-fullscreen", (e) => { fsMuted = !!e.payload; });
    window.__TAURI__.event.listen("pet-privacy", (e) => { pwMuted = !!e.payload; });
  } catch {}
}

/* ---- T52 提醒路由: 桌宠开着 → 只在宠物头顶气泡弹; 关着 → 本窗口按原样弹 ----
   现状是宠物气泡和主窗横幅/系统通知两边重复弹, 同一条提醒抢两次眼球。
   桌宠可见状态: 初始用 get_pet_visible 拉一次, 之后由壳广播的 pet-visibility 事件驱动
   (托盘/右键/设置页开关都走 set_pet_mode → set_pet_visible → 广播, 三处改的都算)。
   浏览器没有桌宠概念, petShown 恒 false, 行为与之前完全一致。 */
let petShown = false;
if (window.__TAURI_INTERNALS__) {
  try {
    window.__TAURI_INTERNALS__.invoke("get_pet_visible")
      .then((v) => { petShown = !!v; })
      .catch(() => {});
    window.__TAURI__?.event?.listen("pet-visibility", (e) => { petShown = !!e.payload; });
  } catch {}
}

/* 应用内横幅: 提醒到达时直接出现在窗口里(T48)。以前只发系统通知 —— 网页在前台时压根不发,
   桌面壳则要看 Windows 通知权限和勿扰模式, 结果是"测了一次提醒, 什么都没看见"。 */
function showBanner(title, body) {
  let box = document.getElementById("reminder-box");
  if (!box) {
    box = document.createElement("div");
    box.id = "reminder-box";
    box.setAttribute("role", "status");
    document.body.appendChild(box);
  }
  const b = document.createElement("div");
  b.className = "rem-banner";
  b.innerHTML = `<b>${esc(title)}</b><p>${esc(body.slice(0, 200))}</p><span class="rem-go">${t("push.viewReminders")}</span>`;
  const dismiss = () => { b.classList.remove("show"); setTimeout(() => b.remove(), 300); };
  // 走深链 #work-reminders: setView 会拉开手机抽屉并切到「提醒」页签(桌面/手机同一套)
  b.onclick = () => { location.hash = "#work-reminders"; dismiss(); };
  box.appendChild(b);
  while (box.children.length > 3) box.firstElementChild.remove();   // 连着来几条: 最多叠三张
  requestAnimationFrame(() => b.classList.add("show"));
  setTimeout(dismiss, 10_000);
}

/* 配置在别处被改了(聊天里 AI 捏猫 / 手机端改设置 / 托盘切换): 派发全局事件, 由关心它的视图自己订阅。
   用事件而不是直接 import settings.js —— 后者已经 import 本文件(toggleWebPush), 反过来再
   import 会形成环; 事件让依赖方向保持单向。 */
function onConfigChanged() {
  window.dispatchEvent(new CustomEvent("echo:config-changed"));
}

function onTrigger(ev) {
  const label = TRIGGER_LABEL[ev.name] ? t(TRIGGER_LABEL[ev.name]) : (ev.name || t("reminders.title"));
  const title = `Echo · ${label}`;
  reminderArrived();  // 未读点不静音: 静音的只是"弹出来", 不该静音"有消息"这件事
  if (fsMuted || pwMuted) return;
  if (petShown) return;   // T52: 桌宠开着 → 宠物头顶气泡负责弹, 本窗口不重复抢眼球
  // 横幅只放提醒正文: 正文本身就是一句完整的话, 前面再挂"1 条待办临期/逾期: …"只是噪音;
  // 系统通知里保留原因 —— 锁屏/切窗时那一眼要靠它认出是哪件事
  showBanner(title, (ev.content || "").slice(0, 200));
  // 系统通知只补"人不在看这个窗口"的时候: 窗口在前台时横幅已经够醒目, 再弹一条系统通知就是重复打扰
  if (document.hidden || !document.hasFocus())
    notify(title, ((ev.reason ? t("push.reasonPrefix", { reason: ev.reason }) : "") + (ev.content || "")).slice(0, 140));
}

async function notify(title, body) {
  // 系统通知开关(T62, 设置→提醒与推送): 关掉后提醒照常入库、应用内横幅照常, 只是不弹系统通知
  if (localStorage.getItem("echo_notify_off") === "1") return;
  try {
    const t = window.__TAURI__;
    if (t?.notification?.notify) {  // 桌面壳: 系统原生通知
      await t.notification.notify({ title, body });
      return;
    }
  } catch (e) { console.warn("系统通知失败:", e); }   // 不静默吞掉: 桌面壳通知没弹时日志里要查得到原因
  try {
    if (!("Notification" in window)) return;
    if (Notification.permission === "default") await Notification.requestPermission();
    if (Notification.permission === "granted") {   // 什么时候发由调用方决定(onTrigger)
      const n = new Notification(title, { body });
      // 页面里 new 出来的通知走不到 sw.js 的 notificationclick, 不接 onclick 就是点了没反应
      n.onclick = () => { window.focus(); n.close(); };
    }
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
    if (window.__TAURI__) { toast(t("push.desktopUsesSystem"), "ok"); return; }
    if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
      toast(t("push.noSupport"), "no"); return;
    }
    if (localStorage.getItem("echo_webpush") === "on") {  // 关闭: 注销订阅
      const reg = await navigator.serviceWorker.getRegistration();
      const sub = reg && await reg.pushManager.getSubscription();
      if (sub) {
        api("/push/unsubscribe", { method: "POST", body: JSON.stringify({ endpoint: sub.endpoint }) }).catch(() => {});
        await sub.unsubscribe().catch(() => {});
      }
      localStorage.removeItem("echo_webpush");
      btn.textContent = t("push.enable");
      toast(t("push.disabled"), "ok");
      return;
    }
    const vapid = await api("/push/vapid").then(r => r.json());
    if (!vapid.enabled || !vapid.public_key) {
      toast(t("push.serverOff"), "no"); return;
    }
    const perm = await Notification.requestPermission();
    if (perm !== "granted") { toast(t("push.permDenied"), "no"); return; }
    const reg = await navigator.serviceWorker.register("/sw.js")
      .catch(() => navigator.serviceWorker.getRegistration());
    const ready = reg || await navigator.serviceWorker.ready;
    const sub = await ready.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: b64ToUint8Array(vapid.public_key),
    });
    const j = sub.toJSON();
    // 后端三种拒绝(信息不全/非 https/内网地址)都回 200 + ok:false, api() 只看 HTTP 状态,
    // 所以必须自己判 ok —— 否则订阅根本没存下, 界面却写"已启用", 用户以为离线也能收到。
    const r = await api("/push/subscribe", {
      method: "POST",
      body: JSON.stringify({ endpoint: j.endpoint, keys: j.keys }),
    }).then(x => x.json());
    if (!r.ok) throw new Error(r.error || t("push.rejected"));
    localStorage.setItem("echo_webpush", "on");
    btn.textContent = t("push.disable");
    toast(t("push.enabled"), "ok");
  } catch (err) {
    toast(`✗ ${err.message}`, "no");
  }
}
