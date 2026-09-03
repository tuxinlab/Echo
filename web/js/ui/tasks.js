/* 待办面板. */
import { api } from "../api.js";
import { $, esc, fmtDue } from "../dom.js";

export async function refreshTasks() {
  try {
    const tasks = await (await api("/tasks?status=open")).json();
    const el = $("#task-list");
    if (!tasks.length) { el.innerHTML = `<div class="empty">没有待办<br>和 Echo 说“帮我记一下…”</div>`; return; }
    el.innerHTML = tasks.map(t => {
      const snoozed = t.snoozed_until && new Date(t.snoozed_until) > new Date();
      const due = t.due_at && !snoozed ? fmtDue(t.due_at) : "";
      const sub = [];
      if (due) sub.push(`<span class="due">${due}</span>`);
      if (snoozed) sub.push(`<span class="due">延后至 ${fmtDue(t.snoozed_until)}</span>`);
      if (t.notes) sub.push(esc(t.notes.slice(0, 60)));
      return `<div class="task-card ${due.startsWith("⚠") ? "overdue" : ""}" data-id="${t.id}">
        <div class="row1"><span class="title">${esc(t.title)}</span>
          <div class="ops">
            <button data-op="done" title="完成">✅</button>
            <button data-op="snooze" title="延后一天">😴</button>
          </div></div>
        ${sub.length ? `<div class="sub">${sub.join(" · ")}</div>` : ""}
      </div>`;
    }).join("");
    el.querySelectorAll(".ops button").forEach(b => {
      b.onclick = async () => {
        const id = b.closest(".task-card").dataset.id;
        const body = b.dataset.op === "done" ? { status: "done" } : { snooze_days: 1 };
        await api(`/tasks/${id}`, { method: "PATCH", body: JSON.stringify(body) });
        refreshTasks();
      };
    });
  } catch (e) { console.error(e); }
}
