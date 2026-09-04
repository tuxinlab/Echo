/* 记忆面板: 列表/搜索/删除. */
import { api } from "../api.js";
import { $, esc, toast } from "../dom.js";

export async function refreshMemories(q = "") {
  try {
    const list = await (await api(`/memories?limit=60&q=${encodeURIComponent(q)}`)).json();
    const el = $("#memory-list");
    if (!list.length) { el.innerHTML = `<div class="empty">${q ? "没有匹配的记忆" : "还没有记忆<br>多和 Echo 聊聊"}</div>`; return; }
    el.innerHTML = list.map(m =>
      `<div class="memory-card"><button class="del" data-id="${m.id}" title="忘记">✕</button>
        <span class="kind">${m.kind}</span>${esc(m.content)}</div>`
    ).join("");
    el.querySelectorAll(".del").forEach(b => {
      b.onclick = async () => {
        if (!confirm("让 Echo 忘记这条记忆? 不可恢复")) return;
        b.disabled = true;
        try {
          await api(`/memories/${b.dataset.id}`, { method: "DELETE" });
          toast("已忘记这条记忆", "ok");
          refreshMemories(q);
        } catch (err) { toast(`✗ 删除失败: ${err.message}`, "no"); b.disabled = false; }
      };
    });
  } catch (e) { console.error(e); }
}
