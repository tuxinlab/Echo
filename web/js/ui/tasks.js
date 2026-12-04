/* 待办面板(T1 日/周视图 + T2 AI 计划). */
import { api } from "../api.js";
import { $, esc, fmtDue, isOverdue, showLoadError, showSkeleton, toast } from "../dom.js";
import { ic } from "../icons.js";
import { t } from "../i18n.js";
import { refreshToday } from "./today.js";

let view = localStorage.getItem("echo-task-view") || "day";

/* 优先级: 类名固定, 文案渲染时现取(模块顶层取 t() 会冻住启动语言) */
const PRIO = () => ({ 1: ["p1", t("tasks.priority.high")], 2: ["p2", t("tasks.priority.medium")], 3: ["p3", t("tasks.priority.low")] });

/* 连点"今天/本周/全部"时, 先发的请求可能后回来, 列表就会停在和选中按钮不一致的那个视图。
   同一个号机制: 只有最新一次请求的结果才允许落地。 */
let taskSeq = 0;

export async function refreshTasks() {
  const seq = ++taskSeq;
  const el = $("#task-list");
  showSkeleton(el, 3);
  try {
    const tasks = await (await api(`/tasks?status=open&view=${view}`)).json();
    if (seq !== taskSeq) return;
    if (!tasks.length) {
      el.innerHTML = `<div class="empty">${view === "day" ? t("tasks.emptyDay") : t("tasks.emptyAll")}<br>${t("tasks.emptyHint")}</div>`;
      return;
    }
    const snoozedNow = t => !!t.snoozed_until && new Date(t.snoozed_until) > new Date();
    const late = t => !snoozedNow(t) && isOverdue(t.due_at);
    /* 逾期降噪: 只把"最该先处理的那一件"标红(延后次数最多、到期最早的优先), 其余逾期项退成灰字。
       规则与 Today 首页的 renderMatter 一致 —— 一片红等于没有重点。 */
    const worst = tasks.filter(late).sort((a, b) =>
      ((b.snooze_count || 0) - (a.snooze_count || 0)) ||
      (new Date(a.due_at) - new Date(b.due_at))
    )[0]?.id ?? null;
    el.innerHTML = tasks.map(task => {
      const snoozed = snoozedNow(task);
      const due = task.due_at && !snoozed ? fmtDue(task.due_at) : "";
      const overdue = late(task);
      const sub = [];
      if (due) sub.push(`<span class="due">${due}</span>`);
      if (snoozed) sub.push(`<span class="due">${t("tasks.snooze", { d: fmtDue(task.snoozed_until) })}</span>`);
      if ((task.snooze_count || 0) >= 2) sub.push(`<span class="snooze-badge">${t("tasks.snoozedTimes", { n: task.snooze_count })}</span>`);
      if (task.notes) sub.push(esc(task.notes.slice(0, 60)));
      const prio = PRIO()[task.priority] || PRIO()[2];
      const cls = overdue ? (task.id === worst ? "overdue late" : "overdue") : "";
      return `<div class="task-card ${cls}" data-id="${task.id}">
        <div class="row1"><span class="prio ${prio[0]}" title="${t("tasks.priorityTitle")}">${prio[1]}</span>
          <span class="title">${esc(task.title)}</span>
          <div class="ops">
            <button data-op="done" title="${t("tasks.done")}">${ic("check", "sm")}</button>
            <select class="snooze" title="${t("tasks.snoozeLabel")}">
              <option value="">${t("tasks.snoozeLabel")}</option>
              <option value="1">${t("tasks.snooze.1d")}</option>
              <option value="preset:tomorrow">${t("tasks.snooze.tomorrow")}</option>
              <option value="3">${t("tasks.snooze.3d")}</option>
              <option value="preset:weekend">${t("tasks.snooze.weekend")}</option>
              <option value="preset:next_monday">${t("tasks.snooze.nextMonday")}</option>
            </select>
          </div></div>
        ${sub.length ? `<div class="sub">${sub.join(" · ")}</div>` : ""}
      </div>`;
    }).join("");
    el.querySelectorAll(".ops button").forEach(b => {
      b.onclick = async () => {
        const id = b.closest(".task-card").dataset.id;
        b.disabled = true;
        try {
          await api(`/tasks/${id}`, { method: "PATCH", body: JSON.stringify({ status: "done" }) });
        } catch (err) {
          // 失败: 按钮标红一下再恢复, 不打断式弹窗(原来是 alert + ✅/❌ 文案互换)
          b.classList.add("failed");
          setTimeout(() => { try { b.classList.remove("failed"); } catch {} }, 1600);
          b.disabled = false;
          toast(t("tasks.doneFailed", { msg: err.message }), "no");
          return;
        }
        refreshTasks(); refreshToday();
      };
    });
    // 延后: 天数走 snooze_days(保持原时刻), 预设走 snooze_preset(服务端解析, 免时区坑)
    el.querySelectorAll(".ops select.snooze").forEach(sel => {
      sel.onchange = async () => {
        const id = sel.closest(".task-card").dataset.id;
        const v = sel.value;
        sel.value = "";
        if (!v) return;
        const body = v.startsWith("preset:") ? { snooze_preset: v.slice(7) } : { snooze_days: parseFloat(v) };
        sel.disabled = true;
        try {
          await api(`/tasks/${id}`, { method: "PATCH", body: JSON.stringify(body) });
        } catch (err) {
          sel.disabled = false;
          toast(t("tasks.snoozeFailed", { msg: err.message }), "no");   // 失败必须出声: 不然下拉弹回"延后"像成功了一样
          return;
        }
        refreshTasks(); refreshToday();
      };
    });
  } catch (e) { if (seq === taskSeq) showLoadError(el, e); console.error(e); }
}

/* 工具栏(视图切换 + 计划按钮)只绑一次, 由 main.js bind() 调用 */
export function initTasksToolbar() {
  /* 示例日期跟着今天走: 写死一个年月日, 过一年就成了界面里的陈年错别字。
     占位符只留最短可用的样子(320px 面板里更长的会被截断), 完整玩法放 title。 */
  const hint = new Date(Date.now() + 3 * 86400000);
  const d = `${hint.getFullYear()}-${String(hint.getMonth() + 1).padStart(2, "0")}-${String(hint.getDate()).padStart(2, "0")}`;
  const input = $("#task-new");
  input.placeholder = t("tasks.addPlaceholderDue", { d });
  input.title = t("tasks.dueHint", { d });
  const views = document.querySelectorAll("#task-views button");
  views.forEach(b => {
    if (b.dataset.view === view) {
      views.forEach(x => x.classList.remove("active"));
      b.classList.add("active");
    }
    b.onclick = () => {
      view = b.dataset.view;
      localStorage.setItem("echo-task-view", view);
      views.forEach(x => x.classList.toggle("active", x === b));
      refreshTasks();
    };
  });
  $("#btn-plan").onclick = async () => {
    const status = $("#plan-status");
    const btn = $("#btn-plan");
    btn.disabled = true;   // 生成要好几秒, 连点会开出两份计划
    status.hidden = false;
    status.textContent = t("tasks.aiPlanning");
    status.className = "small muted";
    try {
      const r = await (await api("/today/plan", { method: "POST" })).json();
      if (r.top && r.top.length) {
        status.textContent = t("tasks.todayPriority", { list: r.top.join(" → ") + (r.note ? ` — ${r.note}` : "") });
        status.className = "small tag-ok";
      } else {
        status.textContent = r.note || t("tasks.planEmpty");
        status.className = "small muted";
      }
    } catch (e) {
      status.textContent = `✗ ${e.message}`;
      status.className = "small tag-no";
    } finally {
      btn.disabled = false;
    }
    refreshTasks(); refreshToday();
  };
}
