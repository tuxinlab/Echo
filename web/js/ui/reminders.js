/* 提醒面板(T48): 「Echo 提醒」账本的可见入口。
   主动消息(待办到期 / 日程 / 意图复活 / 定时触发器)一直都落库, 但 T43 把这个会话从
   会话列表里拿掉之后, 界面上再没有地方看得到它们 —— 用户测了一次"一分钟后提醒我",
   提醒确实到了, 却既没弹出来也找不到记录。这里按时间倒序列出, 关联的待办可以直接点完成。 */
import { api } from "../api.js";
import { $, esc, fmtRel, isOverdue, showLoadError, showSkeleton, toast } from "../dom.js";
import { ic } from "../icons.js";
import { t } from "../i18n.js";
import { refreshTasks } from "./tasks.js";
import { refreshToday } from "./today.js";

const SEEN_KEY = "echo-reminders-seen";   // 最近一次看过提醒的时刻: 之后到达的都算未读
/* T53: 触发器名是后端枚举, 值为语言表 key(不再硬编码中文), 消费处 t(KIND[k] || k) */
const KIND = { task_due: "reminders.taskDue", event_due: "reminders.eventDue", intention_revival: "reminders.intentionRevival", morning_brief: "reminders.morningBrief",
  evening_review: "reminders.eveningReview", daily_plan: "reminders.dailyPlan", memory_reflection: "reminders.memoryReflection" };

let seq = 0;   // 多个触发源并发时只认最新一号(同 todaySeq 套路)

/* 「提醒」页签此刻是否真的看得见: 手机上右栏是滑出层, 拉开了才算 */
function tabVisible() {
  return !$("#tab-reminders").hidden && !$("#app").hidden &&
    (window.innerWidth > 960 || document.body.classList.contains("show-panel"));
}

/* 未读点: 只给"上次看过之后"到达的提醒亮 */
function updateDot(list) {
  const seen = localStorage.getItem(SEEN_KEY), dot = $("#reminder-dot");
  if (dot) dot.hidden = !(seen && list.some(r => new Date(r.created_at) > new Date(seen)));
}

function markSeen() { localStorage.setItem(SEEN_KEY, new Date().toISOString()); }

function taskRow(task) {
  const done = task.status !== "open";
  const over = !done && isOverdue(task.due_at);
  const state = done ? t("reminders.done") : (over ? t("common.overduePlain") : "");
  return `<div class="rem-task${done ? " done" : ""}" data-id="${task.id}">
    <span class="title">${esc(task.title)}</span>
    ${state ? `<span class="due${over ? " over" : ""}">${esc(state)}</span>` : ""}
    ${done ? "" : `<button class="btn ghost tiny" data-done="${task.id}" title="${esc(t("reminders.markDone"))}">${ic("check", "sm")}<span>${esc(t("reminders.done"))}</span></button>`}
  </div>`;
}

function card(r) {
  // "30分"看不出是 30 分钟前还是 30 分钟后 —— 提醒卡补一个完整时间戳的提示
  const when = new Date(r.created_at);
  const whenText = Number.isNaN(when.getTime()) ? "" : when.toLocaleString("zh-CN", {
    month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
  return `<div class="rem-card" data-id="${r.id}">
    <div class="rem-head"><span class="rem-kind">${esc(t(KIND[r.trigger] || r.trigger))}</span>
      <span class="muted tiny mono"${whenText ? ` title="${esc(whenText)}"` : ""}>${fmtRel(r.created_at)}</span></div>
    <div class="rem-body">${esc(r.content)}</div>
    ${r.tasks?.length ? `<div class="rem-tasks">${r.tasks.map(taskRow).join("")}</div>` : ""}
    ${r.events?.length ? `<div class="rem-tasks">${r.events.map(e => `<div class="rem-task"><span class="title">${esc(e.title)}</span></div>`).join("")}</div>` : ""}
  </div>`;
}

export async function refreshReminders() {
  const s = ++seq;
  // 第一次用没有基准: 把存量的都算已读, 否则装上来就顶着一个几十条未读的点
  if (!localStorage.getItem(SEEN_KEY)) markSeen();
  const el = $("#reminder-list"), show = tabVisible();
  if (show) showSkeleton(el, 3);
  let list;
  try { list = await (await api("/reminders?limit=40")).json(); }
  catch (e) { if (s === seq && show) showLoadError(el, e); console.error(e); return; }
  if (s !== seq) return;
  updateDot(list);
  if (!show) return;   // 页签没露面: 只维护未读点
  el.innerHTML = list.length ? list.map(card).join("")
    : `<div class="empty">${esc(t("reminders.empty"))}<br>${esc(t("reminders.emptyHint"))}</div>`;
  if (tabVisible()) { markSeen(); updateDot(list); }   // 等数据的这几百毫秒里可能已被切走
  el.querySelectorAll("[data-done]").forEach(b => {
    b.onclick = async () => {
      b.disabled = true;
      try {
        await api(`/tasks/${b.dataset.done}`, { method: "PATCH", body: JSON.stringify({ status: "done" }) });
      } catch (err) {
        b.disabled = false;
        toast(`${t("reminders.failed")}: ${err.message}`, "no");
        return;
      }
      refreshReminders(); refreshTasks(); refreshToday();
    };
  });
}

/* 提醒刚到(WS 事件): 正看着这一页就就地刷出来; 没看着就点亮未读点 */
export function reminderArrived() {
  if (tabVisible()) { refreshReminders(); return; }
  const dot = $("#reminder-dot");
  if (dot) dot.hidden = false;
}
