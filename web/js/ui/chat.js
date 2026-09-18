/* 聊天: 消息渲染 / 流式发送(可中断) / 附件(选择/粘贴/拖拽). */
import { api, apiUrl, headers, setUnauthorizedHandler } from "../api.js";
import { $, EMOTION_EMOJI, TOOL_LABEL, autoGrow, esc, md, toast } from "../dom.js";
import { readSSE } from "../sse.js";
import { state } from "../store.js";
import { openSetup } from "./setup.js";
import { loadSessions } from "./sessions.js";
import { refreshTasks } from "./tasks.js";
import { pingHealth } from "./health.js";

/* ---------- 渲染 ---------- */
export function renderMessages(msgs) {
  const el = $("#messages");
  if (!msgs.length) {
    el.innerHTML = emptyChatHtml();
    el.querySelectorAll(".chat-empty .chip").forEach(c => {
      c.onclick = () => {
        const input = $("#input");
        input.value = c.dataset.q || c.textContent;
        autoGrow(input);
        input.focus();
      };
    });
    updateScrollBtn();
    return;
  }
  el.innerHTML = msgs.map(m => messageHtml(m.role, m.content, {
    emotion: m.emotion, tools: m.meta && m.meta.had_tools ? [] : null,
    attachments: m.attachments,
  })).join("");
  scrollBottom(true);
}

/* 空会话落地页: 快速开始 */
function emptyChatHtml() {
  const chips = [
    ["📝 帮我记一下…", "帮我记一下："],
    ["📅 今天有什么安排？", "今天有什么安排？"],
    ["🧠 我最近老提什么？", "我最近老提什么？"],
    ["🗑 整理一下我的待办", "帮我整理一下待办，哪些该优先？"],
  ];
  return `<div class="chat-empty">
    <div class="big">🫧</div>
    <div class="hint">和 Echo 说点什么 — 它会记住重要的事、帮你安排待办</div>
    <div class="chips">${chips.map(([label, q]) =>
      `<button class="chip" data-q="${esc(q)}">${esc(label)}</button>`).join("")}</div>
  </div>`;
}

function fileUrl(id) {
  // <img>/<a> 带不了 Authorization 头, 走 require_auth 支持的 ?token= 通道
  const base = apiUrl(`/files/${id}`);
  return state.token ? `${base}?token=${encodeURIComponent(state.token)}` : base;
}

export function messageHtml(role, content, { emotion = null, tools = null, streaming = false, attachments = null } = {}) {
  const isUser = role === "user";
  const avatar = isUser ? "🧑" : "🫧";
  const chips = [];
  if (emotion) chips.push(`<span class="emotion-chip">${EMOTION_EMOJI[emotion] || "🙂"} ${emotion}</span>`);
  if (tools) for (const t of tools) chips.push(`<span class="tool-chip">✓ ${esc(t)}</span>`);
  const atts = (attachments || []).map(a =>
    (a.mime || "").startsWith("image/")
      ? `<img class="attach-thumb hist" src="${fileUrl(a.id)}" alt="${esc(a.name || "")}" loading="lazy" title="${esc(a.name || "")}">`
      : `<a class="attach-file" href="${fileUrl(a.id)}" download="${esc(a.name || "attachment")}">📄 ${esc(a.name || "附件")}</a>`
  ).join("");
  const bodyHtml = isUser ? esc(content) : md(content);   // 助手回复走 Markdown(T11)
  return `<div class="msg ${isUser ? "user" : ""}">
    <div class="avatar">${avatar}</div>
    <div class="body ${isUser ? "" : "md"}">${bodyHtml}${streaming ? '<span class="typing">▍</span>' : ""}
      ${atts ? `<div class="att-row">${atts}</div>` : ""}
      ${chips.length ? `<div class="meta-row">${chips.join("")}</div>` : ""}
    </div>
  </div>`;
}

/* ---------- 滚动: 只在用户本就贴近底部时跟随(读历史不被流式输出拽走) ---------- */
function nearBottom() {
  const el = $("#messages");
  return el.scrollHeight - el.scrollTop - el.clientHeight < 90;
}
export function scrollBottom(force = false) {
  const el = $("#messages");
  if (force || nearBottom()) el.scrollTop = el.scrollHeight;
  updateScrollBtn();
}
function updateScrollBtn() {
  $("#btn-scroll-bottom").hidden = nearBottom();
}

/* ---------- 发送(流式, 可中断) ---------- */
let aborter = null;   // 当前生成的中断器; 非 null 即"正在发送"

export async function sendMessage() {
  if (aborter) { aborter.abort(); return; }   // 发送中再点 = 停止生成
  const input = $("#input");
  const text = input.value.trim();
  if ((!text && !state.attachments.length)) return;
  if (!text && state.attachments.length && !confirm("不带文字直接发送附件?")) return;
  input.value = ""; autoGrow(input);   // 立即清空: 附件上传耗时, 不能吞掉用户后续输入

  // 上传附件
  const attachmentIds = [];
  for (const a of state.attachments) {
    try {
      const fd = new FormData();
      fd.append("file", a.file);
      const r = await api("/attachments", { method: "POST", body: fd });
      attachmentIds.push((await r.json()).id);
    } catch (e) {
      toast(`✗ 附件上传失败(未随消息发送): ${a.name}`, "no");
      console.error(e);
    }
  }
  const attachedNames = state.attachments.map(a => a.name);
  state.attachments.forEach(a => a.localUrl && URL.revokeObjectURL(a.localUrl));
  state.attachments = [];
  renderAttachRow();

  // 本地先渲染用户消息 + 占位
  const msgsEl = $("#messages");
  if ($(".chat-empty")) msgsEl.innerHTML = "";   // 清掉空状态
  const shownText = text + (attachedNames.length ? `\n[附件] ${attachedNames.join(", ")}` : "");
  msgsEl.insertAdjacentHTML("beforeend", messageHtml("user", shownText));
  const replyDiv = document.createElement("div");
  replyDiv.innerHTML = messageHtml("assistant", "", { streaming: true });
  const msgEl = replyDiv.firstChild;
  msgEl.classList.add("new");
  msgsEl.insertAdjacentElement("beforeend", msgEl);
  scrollBottom(true);
  const bodyEl = msgEl.querySelector(".body");

  // 发送中: 按钮变"停止"
  const sendBtn = $("#btn-send");
  aborter = new AbortController();
  state.sending = true;
  sendBtn.classList.add("stopping");
  sendBtn.textContent = "■ 停止";

  let content = "", emotion = null;
  const tools = [];
  try {
    const resp = await fetch(apiUrl("/chat"), {
      method: "POST",
      headers: headers(),
      body: JSON.stringify({ session_id: state.sessionId, content: text, attachment_ids: attachmentIds }),
      signal: aborter.signal,
    });
    if (resp.status === 401) { openSetup("令牌无效或未填写"); throw new Error("401"); }
    if (!resp.ok) throw new Error(await resp.text());

    await readSSE(resp, (ev) => {
      if (ev.type === "session") {
        state.sessionId = ev.session_id;
      } else if (ev.type === "delta") {
        content += ev.text;
        let tn = bodyEl.childNodes[0];
        if (!tn || tn.nodeType !== 3) {
          tn = document.createTextNode("");
          bodyEl.insertBefore(tn, bodyEl.firstChild);
        }
        tn.textContent = content;
        scrollBottom();
      } else if (ev.type === "tool") {
        tools.push(`${TOOL_LABEL[ev.name] || ev.name}${ev.result && ev.result.ok ? "" : "(失败)"}`);
      } else if (ev.type === "emotion") {
        emotion = ev.emotion;
      } else if (ev.type === "done") {
        content = ev.content || content;
      } else if (ev.type === "error") {
        content += `\n[出错] ${ev.message}`;
      }
    });
  } catch (e) {
    if (e.name === "AbortError") {
      content += "\n\n(已停止生成)";
    } else {
      content += `\n[发送失败] ${e.message}`;
      console.error(e);
    }
  }

  // 重绘最终气泡(助手走 Markdown)
  const wrap = bodyEl.closest(".msg");
  wrap.outerHTML = messageHtml("assistant", content || "(空)", {
    emotion, tools: tools.length ? tools : null,
  });
  aborter = null;
  state.sending = false;
  sendBtn.classList.remove("stopping");
  sendBtn.textContent = "发送";
  loadSessions(); refreshTasks(); pingHealth();
  updateScrollBtn();
  $("#input").focus();
}

/* ---------- 附件 ---------- */
export function addAttachmentFile(file, fallbackPrefix) {
  const mime = file.type || "application/octet-stream";
  const ext = (mime.split("/")[1] || "bin").split("+")[0].replace("jpeg", "jpg");
  const ts = new Date().toTimeString().slice(0, 8).replaceAll(":", "-");
  // 截图粘贴的 file.name 常是空或 "image.png", 重命名带时间戳
  const name = (file.name && file.name !== "image.png")
    ? file.name : `${fallbackPrefix}-${ts}.${ext}`;
  state.attachments.push({ file, name, mime, localUrl: URL.createObjectURL(file) });
}

export function renderAttachRow() {
  $("#attach-row").innerHTML = state.attachments.map((a, i) => {
    const thumb = (a.localUrl && a.mime.startsWith("image/"))
      ? `<img class="attach-thumb" src="${a.localUrl}" alt="">`
      : (a.mime.startsWith("image/") ? "🖼" : "📄");
    return `<span class="attach-chip" data-i="${i}" title="${esc(a.name)} 点击移除">${thumb} <span>${esc(a.name)}</span> ✕</span>`;
  }).join("");
  $("#attach-row").querySelectorAll(".attach-chip").forEach(c => {
    c.onclick = () => {
      const a = state.attachments[+c.dataset.i];
      if (a?.localUrl) URL.revokeObjectURL(a.localUrl);
      state.attachments.splice(+c.dataset.i, 1);
      renderAttachRow();
    };
  });
}

setUnauthorizedHandler((msg) => openSetup(msg));
