/* 待办面板(T1 日/周视图 + T2 AI 计划). */
import { api } from "../api.js";
import { $, esc, fmtDue } from "../dom.js";
import { refreshToday } from "./today.js";

let view = localStorage.getItem("echo-task-view") || "day";

const PRIO = { 1: ["p1", "高"], 2: ["p2", "中"], 3: ["p3", "低"] };

export async function refreshTasks() {
  try {
    const tasks = await (await api(`/tasks?status=open&view=${view}`)).json();
    const el = $("#task-list");
    if (!tasks.length) {
      el.innerHTML = `<div class="empty">${view === "day" ? "今天没有安排" : "没有待办"}<br>和 Echo 说“帮我记一下…”</div>`;
      return;
    }
    el.innerHTML = tasks.map(t => {
      const snoozed = t.snoozed_until && new Date(t.snoozed_until) > new Date();
      const due = t.due_at && !snoozed ? fmtDue(t.due_at) : "";
      const sub = [];
      if (due) sub.push(`<span class="due">${due}</span>`);
      if (snoozed) sub.push(`<span class="due">延后至 ${fmtDue(t.snoozed_until)}</span>`);
      if ((t.snooze_count || 0) >= 2) sub.push(`<span class="snooze-badge">已延后 ${t.snooze_count} 次</span>`);
      if (t.notes) sub.push(esc(t.notes.slice(0, 60)));
      const prio = PRIO[t.priority] || PRIO[2];
      return `<div class="task-card ${due.startsWith("⚠") ? "overdue" : ""}" data-id="${t.id}">
        <div class="row1"><span class="prio ${prio[0]}" title="优先级">${prio[1]}</span>
          <span class="title">${esc(t.title)}</span>
          <div class="ops">
            <button data-op="done" title="完成">✅</button>
            <select class="snooze" title="延后">
              <option value="">😴</option>
              <option value="1">一天</option>
              <option value="preset:tomorrow">明天</option>
              <option value="3">3 天</option>
              <option value="preset:weekend">周末</option>
              <option value="preset:next_monday">下周一</option>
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
          b.disabled = false;
          b.textContent = "❌";
          setTimeout(() => { try { b.textContent = "✅"; } catch {} }, 1500);
          return alert(`完成失败: ${err.message}`);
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
        await api(`/tasks/${id}`, { method: "PATCH", body: JSON.stringify(body) });
        refreshTasks(); refreshToday();
      };
    });
  } catch (e) { console.error(e); }
}

/* 工具栏(视图切换 + 计划按钮)只绑一次, 由 main.js bind() 调用 */
export function initTasksToolbar() {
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
    status.hidden = false;
    status.textContent = "✨ Echo 正在盘今天的日程…";
    status.className = "small muted";
    try {
      const r = await (await api("/today/plan", { method: "POST" })).json();
      if (r.top && r.top.length) {
        status.textContent = `今日优先: ${r.top.join(" → ")}${r.note ? ` — ${r.note}` : ""}`;
        status.className = "small tag-ok";
      } else {
        status.textContent = r.note || "今天没有待办";
        status.className = "small muted";
      }
    } catch (e) {
      status.textContent = `✗ ${e.message}`;
      status.className = "small tag-no";
    }
    refreshTasks(); refreshToday();
  };
}
