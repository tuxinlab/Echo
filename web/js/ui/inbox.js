/* 投递箱(T7): episodes 素材列表 + 转待办/丢弃. */
import { api } from "../api.js";
import { $, esc, toast } from "../dom.js";
import { refreshToday } from "./today.js";
import { refreshTasks } from "./tasks.js";

export async function refreshInbox() {
  try {
    const items = await (await api("/memories?kind=episode&limit=50")).json();
    const el = $("#inbox-list");
    if (!items.length) {
      el.innerHTML = `<div class="empty">投递箱是空的<br>截图 Ctrl+V / 拖文件 / 发链接给 Echo 都会落在这里</div>`;
      return;
    }
    el.innerHTML = items.map(m => `
      <div class="inbox-card" data-id="${m.id}">
        <div class="content">${esc(m.content)}</div>
        <div class="row-ops">
          <span class="muted tiny">${(m.updated_at || "").slice(0, 10)}</span>
          <button data-op="task" title="转成待办">→ 待办</button>
          <button data-op="drop" title="丢弃(不转待办)">丢弃</button>
        </div>
      </div>`).join("");
    el.querySelectorAll(".inbox-card button").forEach(b => {
      b.onclick = async () => {
        const id = b.closest(".inbox-card").dataset.id;
        if (b.dataset.op === "drop" && !confirm("丢弃这条素材? 不转待办, 不可恢复")) return;
        b.disabled = true;
        try {
          if (b.dataset.op === "task") {
            const content = b.closest(".inbox-card").querySelector(".content").textContent;
            await api("/tasks", { method: "POST", body: JSON.stringify({
              title: content.slice(0, 120), notes: "来自投递箱" }) });
            toast("已转为待办 ✓", "ok");
          }
          await api(`/memories/${id}`, { method: "DELETE" });  // 转待办后素材视为已处理
          refreshInbox(); refreshToday(); refreshTasks();
        } catch (err) {
          toast(`✗ ${err.message}`, "no");
          b.disabled = false;
        }
      };
    });
  } catch (e) { console.error(e); }
}
