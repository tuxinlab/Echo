/* 会话列表与切换. */
import { api } from "../api.js";
import { $, confirmBox, dayBucket, esc, fmtRel, showLoadError, showSkeleton, toast } from "../dom.js";
import { ic } from "../icons.js";
import { state } from "../store.js";
import { renderMessages, stopInflight } from "./chat.js";

export async function loadSessions() {
  const seq = ++listSeq;   // 多个触发源(boot/发消息完/推送/删除)并发, 只认最新一号
  const el = $("#session-list");
  showSkeleton(el, 6, "tight");
  try {
    const list = await (await api("/sessions")).json();
    if (seq !== listSeq) return;
    state.sessions = list;
    renderSessions();
  } catch (e) { if (seq === listSeq) showLoadError(el, e); console.error(e); }
}

let listSeq = 0;

function renderSessions() {
  const el = $("#session-list");
  // 后端按 updated_at 倒序返回, 所以同一天的会话必然连成一片 —— 只在组的第一条前插分隔标题
  let bucket = "";
  el.innerHTML = state.sessions.map(s => {
    const g = dayBucket(s.updated_at);
    const head = g === bucket ? "" : ((bucket = g), `<div class="s-group">${g}</div>`);
    return `${head}<div class="session-item ${s.id === state.sessionId ? "active" : ""}" data-id="${s.id}" title="${esc(s.title)}（悬停删除，或右键删除）">
       <span class="t-title">${esc(s.title)}</span>
       <span class="t-time">${fmtRel(s.updated_at)}</span>
       <button class="t-del" title="删除会话">${ic("x", "sm")}</button>
     </div>`;
  }).join("");
  el.querySelectorAll(".session-item").forEach(item => {
    item.onclick = (e) => {
      if (e.target.closest(".t-del")) return;
      switchSession(item.dataset.id);
    };
    const del = async () => {
      const name = item.querySelector(".t-title").textContent;
      if (!(await confirmBox({
        title: `删除会话「${name}」？`,
        body: "这个会话里的消息一并删除，找不回来。记忆不受影响。",
        ok: "删除", danger: true,
      }))) return;
      try {
        await api(`/sessions/${item.dataset.id}`, { method: "DELETE" });
        toast("会话已删除", "ok");
        if (state.sessionId === item.dataset.id) {
          // 删除的是当前会话: 必须先停在飞的生成/拉取, 否则 SSE 的 session 事件
          // 会把刚删掉的会话 id 复活进全局状态(界面看着是"新对话", 状态里是幽灵会话)
          switchSeq++;
          stopInflight();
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

/* 快速连点两个会话时, 先发的请求可能后回来 —— 不加序号就会把上一个会话的消息
   画进当前视图(标题是 B, 内容是 A)。和 chat.js 的 streamSeq 同一套路。 */
let switchSeq = 0;

export async function newChat() {
  switchSeq++;         // 作废在飞的会话拉取, 否则迟到的消息会盖掉这个空白新对话
  stopInflight();   // 生成中开新对话: 先停掉在飞的流, 否则它会把 sessionId 改回旧会话
  state.sessionId = null;
  $("#chat-title").textContent = "新对话";
  $("#chat-sub").textContent = "";
  renderMessages([]);
  document.body.classList.remove("show-sessions");  // 手机端选完自动收起浮层(T9)
  $("#input").focus();
}

export async function switchSession(id) {
  const seq = ++switchSeq;
  if (id !== state.sessionId) stopInflight();   // 切走即在飞的回复不再往当前视图里画
  state.sessionId = id;
  // 标题/选中态立刻落定: 点谁就该马上看到谁, 不等网络
  const sess = state.sessions.find(s => s.id === id);
  $("#chat-title").textContent = sess ? sess.title : "";
  document.querySelectorAll(".session-item").forEach(x =>
    x.classList.toggle("active", x.dataset.id === id));
  document.body.classList.remove("show-sessions");  // 手机端选完自动收起浮层(T9)
  let msgs;
  try {
    msgs = await (await api(`/sessions/${id}/messages`)).json();
  } catch (e) {
    if (seq === switchSeq) toast(`会话打不开: ${e.message}`, "no");
    return;
  }
  if (seq !== switchSeq) return;   // 已经切到别的会话了, 这份迟到的结果丢掉
  $("#chat-sub").textContent = msgs.length ? `${msgs.length} 条消息` : "";
  renderMessages(msgs);
}
