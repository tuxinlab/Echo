/* Echo Web 客户端入口 — 无构建步骤, 浏览器与 Tauri 桌面壳共用.
   架构约束: 薄客户端, 全部状态在后端; 换载体只需换壳.
   模块: store(状态) api(HTTP) sse(流解析) push(WS) theme(深浅主题) ui/*(界面各面板) */
import { $, autoGrow, initLightbox } from "./dom.js";
import { api } from "./api.js";
import { state, inTauri } from "./store.js";
import { connectWS } from "./push.js";
import { initTheme } from "./theme.js";
import { setBootHandler, openSetup, tryConnect } from "./ui/setup.js";
import { loadSessions, newChat, switchSession } from "./ui/sessions.js";
import { addAttachmentFile, renderAttachRow, renderMessages, sendMessage, scrollBottom } from "./ui/chat.js";
import { refreshTasks, initTasksToolbar } from "./ui/tasks.js";
import { refreshToday } from "./ui/today.js";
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
  clearInterval(healthTimer);
  healthTimer = setInterval(pingHealth, 30000);   // 周期探活: 后端重启/断网时状态点能自愈
}
let healthTimer = 0;
setBootHandler(boot);

initTheme();
initLightbox();
bind();
if (inTauri() && !state.backend) {
  openSetup();  // 桌面壳内无同源后端, 必须先配置
} else {
  if (state.backend === null) state.backend = "";  // 浏览器: 默认同源
  $("#backend-label").textContent =
    (state.backend || location.origin) === location.origin ? "本地" : state.backend.replace(/^https?:\/\//, "");
  boot();
}
