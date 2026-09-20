/* 会话列表与切换. */
import { api } from "../api.js";
import { $, esc, fmtRel, toast } from "../dom.js";
import { state } from "../store.js";
import { renderMessages, stopInflight } from "./chat.js";

export async function loadSessions() {
  const list = await (await api("/sessions")).json();
  state.sessions = list;
  renderSessions();
}

function renderSessions() {
  const el = $("#session-list");
  el.innerHTML = state.sessions.map(s =>
    `<div class="session-item ${s.id === state.sessionId ? "active" : ""}" data-id="${s.id}" title="${esc(s.title)} (悬停 ✕ 或右键删除)">
       <span class="t-title">${esc(s.title)}</span>
       <span class="t-time">${fmtRel(s.updated_at)}</span>
       <button class="t-del" title="删除会话">✕</button>
     </div>`).join("");
  el.querySelectorAll(".session-item").forEach(item => {
    item.onclick = (e) => {
      if (e.target.closest(".t-del")) return;
      switchSession(item.dataset.id);
    };
    const del = async () => {
      if (!confirm(`删除会话「${item.querySelector(".t-title").textContent}」? 该会话消息一并删除, 不可恢复`)) return;
      try {
        await api(`/sessions/${item.dataset.id}`, { method: "DELETE" });
        toast("会话已删除", "ok");
        if (state.sessionId === item.dataset.id) {
          state.sessionId = null;
          $("#chat-title").textContent = "新对话";
          $("#chat-sub").textContent = "";
          renderMessages([]);
        }
        loadSessions();
      } catch (err) { toast(`✗ 删除失败: ${err.message}`, "no"); }
    };
    item.querySelector(".t-del").onclick = (e) => { e.stopPropagation(); del(); };
    item.oncontextmenu = (e) => { e.preventDefault(); del(); };
  });
}

export async function newChat() {
  stopInflight();   // 生成中开新对话: 先停掉在飞的流, 否则它会把 sessionId 改回旧会话
  state.sessionId = null;
  $("#chat-title").textContent = "新对话";
  $("#chat-sub").textContent = "";
  renderMessages([]);
  document.body.classList.remove("show-sessions");  // 手机端选完自动收起浮层(T9)
  $("#input").focus();
}

export async function switchSession(id) {
  if (id !== state.sessionId) stopInflight();   // 切走即在飞的回复不再往当前视图里画
  state.sessionId = id;
  const msgs = await (await api(`/sessions/${id}/messages`)).json();
  const sess = state.sessions.find(s => s.id === id);
  $("#chat-title").textContent = sess ? sess.title : "";
  $("#chat-sub").textContent = msgs.length ? `${msgs.length} 条消息` : "";
  renderMessages(msgs);
  // 本地更新选中态即可, 不再整表重拉(切会话省一次请求)
  document.querySelectorAll(".session-item").forEach(x =>
    x.classList.toggle("active", x.dataset.id === id));
  document.body.classList.remove("show-sessions");  // 手机端选完自动收起浮层(T9)
}
