/* 投递箱(T7): episodes 素材列表 + 转待办/丢弃. */
import { api } from "../api.js";
import { $, confirmBox, esc, showLoadError, showSkeleton, toast } from "../dom.js";
import { ic } from "../icons.js";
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
      el.innerHTML = `<div class="empty">投递箱是空的<br>截图 Ctrl+V / 拖文件 / 发链接给 Echo 都会落在这里</div>`;
      return;
    }
    el.innerHTML = items.map(m => `
      <div class="inbox-card" data-id="${m.id}">
        <div class="content long toggle" style="--clamp:4" title="点开展看全文">${esc(m.content)}</div>
        <div class="row-ops">
          <span class="muted tiny mono">${(m.updated_at || "").slice(0, 10)}</span>
          <button data-op="task" title="转成待办">${ic("check", "sm")}<span>待办</span></button>
          <button data-op="drop" title="丢弃(不转待办)">${ic("x", "sm")}<span>丢弃</span></button>
        </div>
      </div>`).join("");
    el.querySelectorAll(".inbox-card button").forEach(b => {
      b.onclick = async () => {
        const id = b.closest(".inbox-card").dataset.id;
        if (b.dataset.op === "drop" && !(await confirmBox({
          title: "丢弃这条素材？",
          body: "不会转成待办，也不留在记忆里，删掉找不回来。",
          ok: "丢弃", danger: true,
        }))) return;
        b.disabled = true;
        try {
          if (b.dataset.op === "task") {
            const content = b.closest(".inbox-card").querySelector(".content").textContent;
            await api("/tasks", { method: "POST", body: JSON.stringify({
              title: content.slice(0, 120), notes: "来自投递箱" }) });
            toast("已转为待办", "ok");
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
