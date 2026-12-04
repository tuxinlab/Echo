/* 投递箱(T7): episodes 素材列表 + 转待办/丢弃. */
import { api } from "../api.js";
import { $, confirmBox, esc, showLoadError, showSkeleton, toast } from "../dom.js";
import { ic } from "../icons.js";
import { t } from "../i18n.js";
import { refreshToday } from "./today.js";
import { refreshTasks } from "./tasks.js";

/* 转待办/丢弃会连环刷新, 与 today/tasks 的刷新并发时旧响应不能盖新数据 */
let inboxSeq = 0;

export async function refreshInbox() {
  const seq = ++inboxSeq;
  const el = $("#inbox-list");
  showSkeleton(el, 4);
  try {
    const items = await (await api("/memories?kind=episode&limit=50")).json();
    if (seq !== inboxSeq) return;
    if (!items.length) {
      el.innerHTML = `<div class="empty">${t("inbox.empty")}<br>${t("inbox.emptyHint")}</div>`;
      return;
    }
    el.innerHTML = items.map(m => `
      <div class="inbox-card" data-id="${m.id}">
        <div class="content long toggle" style="--clamp:4" title="${t("inbox.expandHint")}">${esc(m.content)}</div>
        <div class="row-ops">
          <span class="muted tiny mono">${(m.updated_at || "").slice(0, 10)}</span>
          <button data-op="task" title="${t("inbox.toTask")}">${ic("check", "sm")}<span>${t("inbox.toTaskShort")}</span></button>
          <button data-op="drop" title="${t("inbox.discardHint")}">${ic("x", "sm")}<span>${t("inbox.discard")}</span></button>
        </div>
      </div>`).join("");
    el.querySelectorAll(".inbox-card button").forEach(b => {
      b.onclick = async () => {
        const id = b.closest(".inbox-card").dataset.id;
        if (b.dataset.op === "drop" && !(await confirmBox({
          title: t("inbox.discardConfirmTitle"),
          body: t("inbox.discardConfirmBody"),
          ok: t("inbox.discard"), danger: true,
        }))) return;
        b.disabled = true;
        try {
          if (b.dataset.op === "task") {
            const content = b.closest(".inbox-card").querySelector(".content").textContent;
            await api("/tasks", { method: "POST", body: JSON.stringify({
              title: content.slice(0, 120), notes: t("inbox.fromInbox") }) });
            toast(t("inbox.converted"), "ok");
          }
          await api(`/memories/${id}`, { method: "DELETE" });  // 转待办后素材视为已处理
          refreshInbox(); refreshToday(); refreshTasks();
        } catch (err) {
          toast(err.message, "no");
          b.disabled = false;
        }
      };
    });
  } catch (e) { if (seq === inboxSeq) showLoadError(el, e); console.error(e); }
}
