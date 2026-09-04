/* 今日面板(T29): 五段式一屏——今天/最近在想/未处理素材/很久以前想做/连延点名. */
import { api } from "../api.js";
import { $, esc } from "../dom.js";
import { refreshTasks } from "./tasks.js";

function fmtDue(iso) {
  if (!iso) return "无时间";
  const d = new Date(iso), now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  if (d < now) return `⚠ 逾期${sameDay ? "" : ` ${d.getMonth() + 1}/${d.getDate()}`}`;
  return sameDay ? `今天 ${hm}` : `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
}

function section(icon, title, items, empty, cls = "") {
  if (!items || !items.length) {
    return `<div class="today-sec ${cls}"><b>${icon} ${title}</b><div class="empty">${empty}</div></div>`;
  }
  return `<div class="today-sec ${cls}"><b>${icon} ${title}</b>${items.join("")}</div>`;
}

export async function refreshToday() {
  try {
    const d = await (await api("/today")).json();
    const el = $("#today-list");
    const todayItems = d.today_tasks.map(t =>
      `<div class="today-item" data-id="${t.id}">
        <span class="title">${esc(t.title)}</span><span class="due ${t.due_at && new Date(t.due_at) < new Date() ? "over" : ""}">${fmtDue(t.due_at)}</span>
      </div>`);
    const wantItems = (d.intentions || []).map(m =>
      `<div class="today-item"><span class="title">${esc(m.content)}</span><span class="muted tiny">提过 ${m.mention_count} 次</span></div>`);
    const inboxItems = (d.inbox || []).map(m =>
      `<div class="today-item"><span class="title">${esc(m.content)}</span></div>`);
    const longagoItems = (d.longago || []).map(m =>
      `<div class="today-item"><span class="title">${esc(m.content)}</span><span class="muted tiny">${(m.updated_at || "").slice(0, 10)}</span></div>`);
    const nudge = d.nudge
      ? `<div class="today-item nudge"><span class="title">${esc(d.nudge.title)}</span>
           <span class="due over">已延后 ${d.nudge.snooze_count} 次</span>
           <button class="btn ghost tiny" data-nudge-done="${d.nudge.id}">先放下</button></div>`
      : [];
    el.innerHTML =
      section("🔥", "今天", todayItems, "今天没有安排。和 Echo 说「帮我记一下…」") +
      section("💭", "你最近一直在想", wantItems, "反复提起的意向会出现在这里") +
      section("📥", `未处理素材 (${d.inbox_count ?? 0})`, inboxItems, "随手发来的截图/链接会沉淀在这里") +
      section("🕰", "很久以前你想做", longagoItems, "还没有被遗忘的旧想法") +
      section("🤖", "我想提醒你", nudge, "没有拖延过多的事情, 干得漂亮", "nudge-sec");
    // 连延点名: 一键完成
    el.querySelectorAll("[data-nudge-done]").forEach(b => {
      b.onclick = async () => {
        await api(`/tasks/${b.dataset.nudgeDone}`, { method: "PATCH", body: JSON.stringify({ status: "done" }) });
        refreshToday(); refreshTasks();
      };
    });
    // 点今天的事项 → 跳待办 Tab
    el.querySelectorAll(".today-sec:first-child .today-item").forEach(it => {
      it.onclick = () => document.querySelector('.tab[data-tab="tasks"]')?.click();
    });
  } catch (e) { console.error(e); }
}
