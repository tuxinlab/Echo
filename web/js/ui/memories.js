/* 记忆面板: 列表/搜索/删除. */
import { api } from "../api.js";
import { $, esc } from "../dom.js";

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
      b.onclick = async () => { await api(`/memories/${b.dataset.id}`, { method: "DELETE" }); refreshMemories(q); };
    });
  } catch (e) { console.error(e); }
}
