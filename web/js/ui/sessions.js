/* 会话列表与切换. */
import { api } from "../api.js";
import { $, esc, toast } from "../dom.js";
import { state } from "../store.js";
import { renderMessages } from "./chat.js";

export async function loadSessions() {
  const list = await (await api("/sessions")).json();
  state.sessions = list;
  const el = $("#session-list");
  el.innerHTML = list.map(s =>
    `<div class="session-item ${s.id === state.sessionId ? "active" : ""}" data-id="${s.id}" title="${esc(s.title)} (右键删除)">${esc(s.title)}</div>`
  ).join("");
  el.querySelectorAll(".session-item").forEach(item => {
    item.onclick = () => switchSession(item.dataset.id);
    item.oncontextmenu = async (e) => {
      e.preventDefault();
      if (!confirm(`删除会话「${item.textContent}」? 该会话消息一并删除, 不可恢复`)) return;
      try {
        await api(`/sessions/${item.dataset.id}`, { method: "DELETE" });
        toast("会话已删除", "ok");
        if (state.sessionId === item.dataset.id) { state.sessionId = null; renderMessages([]); }
        loadSessions();
      } catch (err) { toast(`✗ 删除失败: ${err.message}`, "no"); }
    };
  });
}

export async function newChat() {
  state.sessionId = null;
  $("#chat-title").textContent = "新对话";
  $("#chat-sub").textContent = "";
  renderMessages([]);
  document.body.classList.remove("show-sessions");  // 手机端选完自动收起浮层(T9)
  $("#input").focus();
}

export async function switchSession(id) {
  state.sessionId = id;
  const msgs = await (await api(`/sessions/${id}/messages`)).json();
  const sess = state.sessions.find(s => s.id === id);
  $("#chat-title").textContent = sess ? sess.title : "";
  $("#chat-sub").textContent = "";
  renderMessages(msgs);
  loadSessions();
  document.body.classList.remove("show-sessions");  // 手机端选完自动收起浮层(T9)
}
