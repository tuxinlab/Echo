/* 数据变更集散(T44): 谁的数据变了 → 该刷哪些视图, 只在这里答一次.
   以前每个调用点自己记得去刷哪些面板 —— 聊天收尾只刷了待办, 今日面板要切一次
   页面才更新; 调度器的后台改动(到期扫描/反思合并/日计划)、手机分享这些入口
   更是连调用点都没有。现在后端在表写入提交后经 WS 广播 {"type":"change","kinds":[…]},
   这里按"当前看得见的视图"分发刷新; 本地操作的直接刷新保留(不等一个网络往返),
   广播带来的重复刷新由限流闸吸收。 */
import { $ } from "./dom.js";
import { refreshPushDot } from "./ui/pushdot.js";
import { loadSessions } from "./ui/sessions.js";
import { refreshTasks } from "./ui/tasks.js";
import { refreshToday } from "./ui/today.js";
import { refreshInbox } from "./ui/inbox.js";
import { refreshMemories } from "./ui/memories.js";
import { refreshReminders } from "./ui/reminders.js";
import { refreshHome } from "./ui/home.js";

/* 限流闸: 同一个视图 250ms 内不重复起请求 —— 一轮对话会连着提交消息/待办/记忆
   好几笔, 每笔都广播一次 change; 各刷新函数自带序号守卫, 这里只挡重复起跑。 */
const lastRun = new Map();

function gated(key, fn) {
  if (Date.now() - (lastRun.get(key) || 0) < 250) return;
  lastRun.set(key, Date.now());
  fn();
}

/* 当前"看得见"的面板: 桌面右栏常驻; 手机上是滑出层, 拉开了才算看得见 */
function activeTab() {
  return document.querySelector(".tab.active")?.dataset.tab || "today";
}

function panelVisible() {
  return !$("#app").hidden &&
    (window.innerWidth > 960 || document.body.classList.contains("show-panel"));
}

export function refreshChanged(kinds) {
  const set = new Set(kinds);
  const home = !$("#view-home").hidden;
  const tab = activeTab();
  const panel = panelVisible();
  if (set.has("sessions")) gated("sessions", loadSessions);
  if (set.has("reminders")) gated("reminders", refreshReminders);
  if (set.has("tasks")) {
    if (home) gated("home", refreshHome);
    if (panel && tab === "tasks") gated("tasks", refreshTasks);
    if (panel && tab === "today") gated("today", refreshToday);
    if (panel && tab === "reminders") gated("reminders", refreshReminders);   // 提醒卡里关联待办的状态要跟着变
  }
  if (set.has("events")) {
    if (panel && tab === "today") gated("today", refreshToday);
    else if (home) gated("home", refreshHome);
  }
  if (set.has("memories")) {
    if (home) gated("home", refreshHome);                    // 首页的"最近在想/我替你记着"
    if (panel && tab === "today") gated("today", refreshToday);   // 意图段
    if (panel && tab === "memories")
      gated("memories", () => refreshMemories($("#memory-search")?.value.trim() || ""));
    if (panel && tab === "inbox") gated("inbox", refreshInbox);   // 投递箱也是记忆表(episodes)
  }
  if (set.has("push_status")) gated("push_dot", refreshPushDot);   // T61: 渠道投递失败 → 齿轮红点
}

/* 对账范围: 全部数据视图(各刷新函数按当前可见性自己决定刷不刷)。
   三个"连接回来了"的入口共用同一份: 回到前台 / WS 重连 / 后端探活恢复。 */
const RECONCILE_KINDS = ["sessions", "tasks", "events", "memories", "reminders", "push_status"];

/* 断线/离线期间错过的数据变更补一遍, 停在「连不上后端」的视图也靠它拉回来:
   谁发现"连接回来了"谁调它 */
export function reconcile() {
  refreshChanged(RECONCILE_KINDS);
}

/* 到点/跨天的自然重画: "9:59 还没逾期"的面板不能到 10:01 还挂着旧状态。
   只刷当前看得见的那个主视图, 一次便宜的 GET; 后台标签页不刷(回来时
   visibilitychange 的重连对账会补)。 */
export function initLive() {
  setInterval(() => {
    if (document.hidden) return;
    if (!$("#view-home").hidden) { refreshHome(); return; }
    if (panelVisible()) {
      const tab = activeTab();
      if (tab === "today") refreshToday();
      else if (tab === "tasks") refreshTasks();
      else if (tab === "reminders") refreshReminders();   // 相对时间要跟着走
    }
  }, 60_000);
  document.addEventListener("visibilitychange", () => {
    // 后台标签页错过的时间变化, 回到前台立刻对账(WS 重连在 push.js, 这里管视图);
    // 具体刷哪些由 refreshChanged 按当前可见视图决定
    if (!document.hidden) reconcile();
  });
  /* 后端探活由"不通"转"通"(health.js 派发): 启动时后端还没起来而停在「连不上后端」的
     视图没有别的重试入口, 靠这一下恢复 */
  window.addEventListener("echo:backend-recovered", reconcile);
}
