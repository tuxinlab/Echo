/* Echo Web 客户端入口 — 无构建步骤, 浏览器与 Tauri 桌面壳共用.
   架构约束: 薄客户端, 全部状态在后端; 换载体只需换壳.
   模块: store(状态) api(HTTP) sse(流解析) push(WS) theme(深浅主题) ui/*(界面各面板) */
import { $, autoGrow, initClampToggle, initIconLabels, initLightbox, toast } from "./dom.js";
import { api } from "./api.js";
import { state, inTauri } from "./store.js";
import { connectWS } from "./push.js";
import { initTheme } from "./theme.js";
import { initTypography } from "./typography.js";
import { setBootHandler, openSetup, tryConnect } from "./ui/setup.js";
import { initSessionList, loadSessions, newChat, switchSession } from "./ui/sessions.js";
import { addAttachmentFile, renderAttachRow, renderMessages, sendMessage, stopInflight, syncSendButtons } from "./ui/chat.js";
import { refreshTasks, initTasksToolbar } from "./ui/tasks.js";
import { refreshToday } from "./ui/today.js";
import { refreshReminders } from "./ui/reminders.js";
import { initHome, refreshHome } from "./ui/home.js";
import { refreshInbox } from "./ui/inbox.js";
import { bindMemoryPanel, refreshMemories } from "./ui/memories.js";
import { initLive, refreshChanged } from "./live.js";
import { openSettings } from "./ui/settings.js";
import { pingHealth } from "./ui/health.js";

/* ---------- 事件绑定 ---------- */
function activateTab(name) {
  workWarmed = true;   // 任何一次激活都算"工作台已经热过", 别让 setView 再补一次默认激活
  document.querySelectorAll(".tab").forEach(x => {
    x.classList.remove("active");
    x.setAttribute("aria-selected", "false");
  });
  document.querySelectorAll(".tab-body").forEach(x => x.hidden = true);
  const tab = document.querySelector(`.tab[data-tab="${name}"]`);
  if (tab) { tab.classList.add("active"); tab.setAttribute("aria-selected", "true"); }
  const body = $(`#tab-${name}`);
  if (body) body.hidden = false;
  if (name === "today") refreshToday();
  if (name === "reminders") refreshReminders();
  if (name === "tasks") refreshTasks();
  if (name === "inbox") refreshInbox();
  if (name === "memories") refreshMemories($("#memory-search").value.trim());
}

function syncMobileActive(name) {
  document.querySelectorAll("#mobile-tabbar button").forEach(b => {
    const on = b.dataset.tab === name;
    b.classList.toggle("active", on);
    if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  });
}

/* ---------- 视图: Today 首页 ⇄ 三栏工作台 ⇄ 整页设置 ----------
   首页回答"我现在需要知道什么", 工作台是干活的界面, 设置是整页大面板; 记住上次停在哪儿。
   #home / #work / #settings 深链可跳过记忆值(便于分享和从通知直达)。 */
const VIEW_KEY = "echo-view";

export function setView(name) {
  const home = name === "home", settings = name === "settings", work = !home && !settings;
  const leaving = $("#app");   // 即将被藏起来的那一屏(焦点只可能停在工作台里)
  const hadFocus = document.activeElement;             // 必须在改 hidden 之前取, 之后它已被浏览器清成 body
  $("#view-home").hidden = !home;
  $("#app").hidden = !work;
  $("#view-settings").hidden = !settings;
  localStorage.setItem(VIEW_KEY, name);
  if (home) {
    refreshHome();
  } else if (settings) {
    openSettings();   // 落到上次停留的分类
  } else {
    document.body.classList.remove("show-sessions");
    if (deepTab) {
      // 深链指定了 Tab: 已经预热过也要照办, 否则第二次点通知就只换个 hash 没反应
      document.body.classList.add("show-panel");
      activateTab(deepTab);
      deepTab = "";
    } else {
      document.body.classList.remove("show-panel");
      // 面板数据只在第一次真的看到工作台时拉: 落在家时这些请求首页一个都用不到,
      // 而且 /today 会和 refreshHome() 撞成两次完全相同的请求。
      if (!workWarmed) { workWarmed = true; activateTab(currentTab()); }
    }
  }
  syncMobileActive(home ? "home" : settings ? "settings" : "chat");
  /* 把地址栏同步成当前视图。不写回来的话, URL 会永远停在最后一次点进来的那个深链:
     用户从 #work 点品牌回到首页, hash 仍是 #work —— 下一条通知再 navigate("/index.html#work")
     就成了"跳到同一个 fragment", 浏览器根本不触发 hashchange, 通知只能唤起窗口却切不过去。 */
  try { history.replaceState(null, "", "#" + (home ? "home" : "work")); } catch {}
  // 焦点原本在那一屏里, 切完就没了落脚处, Tab 会从文档顶部重来 —— 交给新出现的一屏
  if (hadFocus && hadFocus !== document.body && leaving.contains(hadFocus))
    (home ? $("#view-home") : $("#app")).focus({ preventScroll: true });
}

/* 深链: #home / #work / #work-settings —— 面板可直达, 也方便从通知点进来。
   手机上右栏是滑出浮层, 所以指定了 tab 就要顺手把它拉开(show-panel 只在 ≤960px 生效) */
function tabExists(name) {
  return [...document.querySelectorAll(".tab")].some(t => t.dataset.tab === name);
}

function viewFromHash() {
  const h = (location.hash || "").replace("#", "");
  const [name, tab] = h.split("-");
  if (name !== "work" && name !== "home" && name !== "settings") return null;
  /* 不认识的 tab 要当没写过: 否则 activateTab("foo") 会先把所有 .tab-body 隐藏、
     再找不到 #tab-foo, 结果整个面板空白(手机上还会滑出一个空抽屉)。 */
  deepTab = name === "work" && tab && tabExists(tab) ? tab : "";
  return name;
}

function initialView() {
  return viewFromHash() ?? (localStorage.getItem(VIEW_KEY) || "home");
}

/* Tauri v2 的 webview 拒绝 target="_blank" 新窗口请求, 附件的跨源 download 也不生效:
   浏览器里一切正常, 桌面壳里回复内的链接和历史附件点击全部没反应。
   桌面壳装了 opener 插件, 这里把这类点击转给系统默认程序打开。 */
function initTauriOpeners() {
  if (!inTauri()) return;
  const invoke = window.__TAURI_INTERNALS__?.invoke;
  if (!invoke) return;
  document.addEventListener("click", (e) => {
    const a = e.target.closest?.("a[target='_blank'], a[download]");
    const url = a?.href;
    if (!url || !/^https?:\/\//.test(url)) return;
    e.preventDefault();
    invoke("plugin:opener|open_url", { url }).catch(() => {});
  }, true);
}

function bind() {
  $("#btn-new-chat").onclick = newChat;
  // 快捷键与侧栏提示一致: Ctrl/Cmd+N 开新对话(输入框聚焦时也不落字, preventDefault 挡掉浏览器新建窗口)
  window.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "n") {
      e.preventDefault();
      newChat();
    }
  });
  $("#btn-send").onclick = sendMessage;
  $("#setup-connect").onclick = tryConnect;
  $("#setup-url").addEventListener("keydown", (e) => { if (e.key === "Enter") tryConnect(); });
  $("#setup-token").addEventListener("keydown", (e) => { if (e.key === "Enter") tryConnect(); });
  const input = $("#input");
  input.addEventListener("input", () => { autoGrow(input); syncSendButtons(); });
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
  // 拖拽文件到聊天区(截图/文件直接拖入): 悬停给出"可以松手"的提示层
  const pane = $("#chat-pane");
  let dragDepth = 0;
  pane.addEventListener("dragenter", () => { dragDepth++; pane.classList.add("dragover"); });
  pane.addEventListener("dragover", (e) => e.preventDefault());
  pane.addEventListener("dragleave", () => {
    if (--dragDepth <= 0) { dragDepth = 0; pane.classList.remove("dragover"); }
  });
  pane.addEventListener("drop", (e) => {
    e.preventDefault();   // 拖非文件内容(选中文字/链接)时禁掉浏览器默认导航, 不然当前页面直接被替换走
    dragDepth = 0; pane.classList.remove("dragover");
    const files = [...(e.dataTransfer?.files || [])];
    if (!files.length) return;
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
      if (t === "settings") { setView("settings"); return; }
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
  // 手机抽屉(会话/右栏)的遮罩: 点外面就该收起, 和点同一个按钮收起是同一件事
  $("#scrim").onclick = () => {
    document.body.classList.remove("show-panel", "show-sessions");
    syncMobileActive("chat");
  };
  // 首页 ⇄ 工作台: 右上角按钮 / 品牌 / 角落 Companion / home.js 里的跳转
  $("#h-work").onclick = () => setView("work");
  // 工作台回首页: 侧栏导航行的「首页」(ZCode 式侧栏没有品牌标题栏, 回首页入口是一行导航)
  $("#btn-sidebar-home").onclick = () => {
    document.body.classList.remove("show-sessions");   // 手机端: 选完收起抽屉
    setView("home");
  };
  $("#comp-face").onclick = () => { setView("work"); $("#input").focus(); };
  window.addEventListener("echo:view", (e) => setView(e.detail));
  /* 应用已经开着时点通知, sw.js 的 client.navigate("/index.html#work") 只是同文档换 hash,
     不会重新加载页面 —— 没有这个监听器, 通知点了就等于没点。 */
  window.addEventListener("hashchange", () => {
    const v = viewFromHash();
    if (v) setView(v);
  });
  $("#task-new").addEventListener("keydown", async (e) => {
    if (e.key === "Enter" && e.target.value.trim()) {
      const v = e.target.value.trim();
      // 支持 "标题 @2026-10-01" 或带时刻的 "标题 @2026-10-01 14:30"(后端 parse_due 两种都认)
      let title = v, due = null;
      const m = v.match(/^(.*?)\s*@\s*(\d{4}-\d{2}-\d{2})(?:\s+(\d{1,2}):(\d{2}))?$/);
      if (m) {
        title = m[1];
        due = m[3]
          ? `${m[2]}T${String(+m[3]).padStart(2, "0")}:${m[4]}`
          : m[2];
      }
      try {
        await api("/tasks", { method: "POST", body: JSON.stringify({ title, due_at: due }) });
        e.target.value = "";
      } catch (err) {
        // fetch 失败不能无声: 输入框里的话还留着, 但用户得知道刚才那下没记上
        toast(`没记上: ${err.message}`, "no");
      }
      // 手动添加也走集散: 今日面板的"今天"段和首页要跟着变, 不能只刷待办列表
      refreshChanged(["tasks"]);
    }
  });
  let searchTimer;
  $("#memory-search").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => refreshMemories(e.target.value.trim()), 300);
  });
  bindMemoryPanel();
  // 左下角快捷区(工作台 sidebar-foot + 首页 home-foot): 地址→改连接, 齿轮→设置
  const openBackendSetup = (e) => { e.preventDefault(); openSetup(); };
  $("#backend-label").onclick = openBackendSetup;
  $("#h-backend-label").onclick = openBackendSetup;
  $("#btn-settings").onclick = () => setView("settings");
  $("#h-settings").onclick = () => setView("settings");
  $("#settings-back").onclick = () => setView("work");
  // 消息区: 滚离底部时浮现"回到底部"按钮
  $("#messages").addEventListener("scroll", () => {
    $("#btn-scroll-bottom").hidden =
      $("#messages").scrollHeight - $("#messages").scrollTop - $("#messages").clientHeight < 90;
  });
  // 这一下是用户主动回到底部, 留给 CSS 的 smooth 滑过去(比瞬移清楚);
  // 流式跟随与打开会话的落底走 chat.js 的瞬时滚动
  $("#btn-scroll-bottom").onclick = () => { $("#messages").scrollTop = $("#messages").scrollHeight; };
  initTasksToolbar();
  initHome();
  initSessionList();   // 侧栏: 快捷键提示 / 搜索过滤 / 滚动渐隐
  initLive();   // 到点/跨天重画 + 前台对账(T44); WS change 事件在 push.js 直接送进 refreshChanged
  syncSendButtons();   // 初始多为空输入: 发送键直接落成置灰态
}

/* ---------- 启动 ---------- */
let workWarmed = false;   // 工作台面板只在第一次真正显示它时拉数据
let deepTab = "";         // #work-tasks 这类深链带进来的 Tab

function currentTab() {
  return document.querySelector(".tab.active")?.dataset.tab || "today";
}

/* 两个左下角标签(工作台/首页)同步同一份后端地址文案 */
function paintBackendLabels() {
  const t = (state.backend || location.origin) === location.origin
    ? "本地" : state.backend.replace(/^https?:\/\//, "");
  document.querySelectorAll(".backend-label").forEach(el => el.textContent = t);
}

function boot() {
  // "更换后端地址"成功会重跑 boot(): 旧后端的会话/消息必须先清干净,
  // 否则新后端会收到旧后端的 session_id(404 或落错会话)
  stopInflight();
  state.sessionId = null;
  state.sessions = [];
  $("#chat-title").textContent = "新对话";
  $("#chat-sub").textContent = "";
  renderMessages([]);
  pingHealth(); loadSessions(); refreshReminders();   // 提醒页签的未读点要先对一次(T48): 错过的提醒要看得见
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

/* 内置后端模式: 每次应用启动先把 sidecar 拉起来再连(幂等命令, 已在跑立即返回)。
   端口可能因占用漂移(8317→8318), 以返回值为准同步 state 与 localStorage。 */
async function bootLocalBackend() {
  if (!inTauri() || localStorage.getItem("echo_backend_mode") !== "local") return;
  try {
    const info = await window.__TAURI_INTERNALS__.invoke("backend_spawn");
    const url = `http://127.0.0.1:${info.port}`;
    state.backend = url;
    localStorage.setItem("echo_backend", url);
    state.token = info.token;
    localStorage.setItem("echo_token", info.token);
    paintBackendLabels();
  } catch (e) {
    console.error("内置后端启动失败", e);
    openSetup(`内置后端启动失败: ${e}`);   // 向导里可改选自定义后端
  }
}

initTheme();
initTypography();
initLightbox();
initClampToggle();
initIconLabels();
initTauriOpeners();
bind();
if (inTauri() && !state.backend) {
  openSetup();  // 桌面壳内无同源后端, 必须先配置(向导里选内置/自定义)
} else {
  (async () => {
    if (state.backend === null) state.backend = "";  // 浏览器: 默认同源
    await bootLocalBackend();   // 本地模式先拉后端(失败时向导已弹出)
    paintBackendLabels();
    boot();
  })();
}
