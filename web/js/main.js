/* Echo Web 客户端入口 — 无构建步骤, 浏览器与 Tauri 桌面壳共用.
   架构约束: 薄客户端, 全部状态在后端; 换载体只需换壳.
   模块: store(状态) api(HTTP) sse(流解析) push(WS) theme(深浅主题) ui/*(界面各面板) */
import { $, autoGrow, initClampToggle, initLightbox } from "./dom.js";
import { api } from "./api.js";
import { state, inTauri } from "./store.js";
import { connectWS } from "./push.js";
import { initTheme } from "./theme.js";
import { initTypography } from "./typography.js";
import { setBootHandler, openSetup, tryConnect } from "./ui/setup.js";
import { loadSessions, newChat, switchSession } from "./ui/sessions.js";
import { addAttachmentFile, renderAttachRow, renderMessages, sendMessage, scrollBottom } from "./ui/chat.js";
import { refreshTasks, initTasksToolbar } from "./ui/tasks.js";
import { refreshToday } from "./ui/today.js";
import { initHome, refreshHome } from "./ui/home.js";
import { refreshInbox } from "./ui/inbox.js";
import { bindMemoryPanel, refreshMemories } from "./ui/memories.js";
import { refreshSettings } from "./ui/settings.js";
import { pingHealth } from "./ui/health.js";

/* ---------- 事件绑定 ---------- */
function activateTab(name) {
  document.querySelectorAll(".tab").forEach(x => x.classList.remove("active"));
  document.querySelectorAll(".tab-body").forEach(x => x.hidden = true);
  const tab = document.querySelector(`.tab[data-tab="${name}"]`);
  if (tab) tab.classList.add("active");
  const body = $(`#tab-${name}`);
  if (body) body.hidden = false;
  if (name === "today") refreshToday();
  if (name === "tasks") refreshTasks();
  if (name === "inbox") refreshInbox();
  if (name === "memories") refreshMemories($("#memory-search").value.trim());
  if (name === "settings") refreshSettings();
}

function syncMobileActive(name) {
  document.querySelectorAll("#mobile-tabbar button").forEach(b =>
    b.classList.toggle("active", b.dataset.tab === name));
}

/* ---------- 视图: Today 首页 ⇄ 三栏工作台 ----------
   首页回答"我现在需要知道什么", 工作台是干活的界面; 记住上次停在哪儿。
   #home / #work 深链可跳过记忆值(便于分享和从通知直达)。 */
const VIEW_KEY = "echo-view";

export function setView(name) {
  const home = name !== "work";
  $("#view-home").hidden = !home;
  $("#app").hidden = home;
  localStorage.setItem(VIEW_KEY, home ? "home" : "work");
  if (!home) document.body.classList.remove("show-panel", "show-sessions");
  else refreshHome();
  syncMobileActive(home ? "home" : "chat");
}

/* 深链: #home / #work / #work-settings —— 面板可直达, 也方便从通知点进来。
   手机上右栏是滑出浮层, 所以指定了 tab 就要顺手把它拉开(show-panel 只在 ≤960px 生效) */
function initialView() {
  const h = (location.hash || "").replace("#", "");
  const [name, tab] = h.split("-");
  if (name === "work" || name === "home") {
    if (tab) queueMicrotask(() => { document.body.classList.add("show-panel"); activateTab(tab); });
    return name;
  }
  return localStorage.getItem(VIEW_KEY) || "home";
}

function bind() {
  $("#btn-new-chat").onclick = newChat;
  $("#btn-send").onclick = sendMessage;
  $("#setup-connect").onclick = tryConnect;
  $("#setup-url").addEventListener("keydown", (e) => { if (e.key === "Enter") tryConnect(); });
  $("#setup-token").addEventListener("keydown", (e) => { if (e.key === "Enter") tryConnect(); });
  const input = $("#input");
  input.addEventListener("input", () => autoGrow(input));
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); }
  });
  $("#btn-attach").onclick = () => $("#file-input").click();
  $("#file-input").onchange = (e) => {
    for (const f of e.target.files) addAttachmentFile(f, "附件");
    e.target.value = "";
    renderAttachRow();
  };
  // 粘贴图片: 截图后 Ctrl+V 直接入附件; 纯文本粘贴不受影响
  input.addEventListener("paste", (e) => {
    const imgs = [...(e.clipboardData?.items || [])]
      .filter(it => it.kind === "file" && it.type.startsWith("image/"));
    if (!imgs.length) return;   // 普通文本粘贴走默认行为
    e.preventDefault();
    for (const it of imgs) {
      const f = it.getAsFile();
      if (f) addAttachmentFile(f, "粘贴");
    }
    renderAttachRow();
  });
  // 拖拽文件到聊天区(截图/文件直接拖入)
  const pane = $("#chat-pane");
  pane.addEventListener("dragover", (e) => e.preventDefault());
  pane.addEventListener("drop", (e) => {
    const files = [...(e.dataTransfer?.files || [])];
    if (!files.length) return;
    e.preventDefault();
    for (const f of files) addAttachmentFile(f, "拖入");
    renderAttachRow();
  });
  // Tab 切换: 右栏 .tab 与手机底部导航共用 activateTab
  document.querySelectorAll(".tab").forEach(t => {
    t.onclick = () => activateTab(t.dataset.tab);
  });
  $("#mobile-tabbar").querySelectorAll("button").forEach(b => {
    b.onclick = () => {
      const t = b.dataset.tab;
      if (t === "home") { setView("home"); return; }
      setView("work");
      if (t === "chat") {
        document.body.classList.remove("show-panel", "show-sessions");
      } else if (t === "sessions") {
        document.body.classList.remove("show-panel");
        document.body.classList.toggle("show-sessions");
      } else {
        document.body.classList.remove("show-sessions");
        document.body.classList.add("show-panel");
        activateTab(t);
      }
      syncMobileActive(t);
    };
  });
  // 首页 ⇄ 工作台: 右上角按钮 / 品牌 / 角落 Companion / home.js 里的跳转
  $("#h-work").onclick = () => setView("work");
  $("#sidebar .brand").onclick = () => setView("home");   // 工作台回首页: 点左上角品牌
  $("#comp-face").onclick = () => { setView("work"); $("#input").focus(); };
  window.addEventListener("echo:view", (e) => setView(e.detail));
  $("#task-new").addEventListener("keydown", async (e) => {
    if (e.key === "Enter" && e.target.value.trim()) {
      const v = e.target.value.trim();
      // 支持 "标题 @2025-09-10" 快速带时间
      let title = v, due = null;
      const m = v.match(/^(.*?)\s*@\s*(\d{4}-\d{2}-\d{2})$/);
      if (m) { title = m[1]; due = m[2]; }
      await api("/tasks", { method: "POST", body: JSON.stringify({ title, due_at: due }) });
      e.target.value = "";
      refreshTasks();
    }
  });
  let searchTimer;
  $("#memory-search").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => refreshMemories(e.target.value.trim()), 300);
  });
  bindMemoryPanel();
  $("#backend-label").onclick = (e) => { e.preventDefault(); openSetup(); };
  // 消息区: 滚离底部时浮现"回到底部"按钮
  $("#messages").addEventListener("scroll", () => {
    $("#btn-scroll-bottom").hidden =
      $("#messages").scrollHeight - $("#messages").scrollTop - $("#messages").clientHeight < 90;
  });
  $("#btn-scroll-bottom").onclick = () => scrollBottom(true);
  initTasksToolbar();
  initHome();
}

/* ---------- 启动 ---------- */
function boot() {
  pingHealth(); loadSessions(); refreshToday(); refreshTasks(); refreshMemories();
  connectWS();
  // PWA(T6): 注册 Service Worker——仅满足"可安装/分享目标"的最小实现; Tauri 壳与非安全上下文跳过
  if (!inTauri() && window.isSecureContext && "serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  if (!state.sessionId) renderMessages([]);   // 空会话落地页(快捷开始)
  setView(initialView());   // 默认落在 Today 首页; #work 深链直达工作台
  clearInterval(healthTimer);
  healthTimer = setInterval(pingHealth, 30000);   // 周期探活: 后端重启/断网时状态点能自愈
}
let healthTimer = 0;
setBootHandler(boot);

initTheme();
initTypography();
initLightbox();
initClampToggle();
bind();
if (inTauri() && !state.backend) {
  openSetup();  // 桌面壳内无同源后端, 必须先配置
} else {
  if (state.backend === null) state.backend = "";  // 浏览器: 默认同源
  $("#backend-label").textContent =
    (state.backend || location.origin) === location.origin ? "本地" : state.backend.replace(/^https?:\/\//, "");
  boot();
}
