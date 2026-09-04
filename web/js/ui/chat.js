/* 聊天: 消息渲染 / 流式发送 / 附件(选择/粘贴/拖拽). */
import { api, apiUrl, headers, setUnauthorizedHandler } from "../api.js";
import { $, EMOTION_EMOJI, TOOL_LABEL, autoGrow, esc, toast } from "../dom.js";
import { readSSE } from "../sse.js";
import { state } from "../store.js";
import { openSetup } from "./setup.js";
import { loadSessions } from "./sessions.js";
import { refreshTasks } from "./tasks.js";
import { pingHealth } from "./health.js";

/* ---------- 渲染 ---------- */
export function renderMessages(msgs) {
  const el = $("#messages");
  el.innerHTML = msgs.map(m => messageHtml(m.role, m.content, {
    emotion: m.emotion, tools: m.meta && m.meta.had_tools ? [] : null,
    attachments: m.attachments,
  })).join("");
  el.scrollTop = el.scrollHeight;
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
  return `<div class="msg ${isUser ? "user" : ""}">
    <div class="avatar">${avatar}</div>
    <div class="body">${esc(content)}${streaming ? '<span class="typing">▍</span>' : ""}
      ${atts ? `<div class="att-row">${atts}</div>` : ""}
      ${chips.length ? `<div class="meta-row">${chips.join("")}</div>` : ""}
    </div>
  </div>`;
}

/* ---------- 发送(流式) ---------- */
export async function sendMessage() {
  const input = $("#input");
  const text = input.value.trim();
  if ((!text && !state.attachments.length) || state.sending) return;
  if (!text && state.attachments.length && !confirm("不带文字直接发送附件?")) return;
  state.sending = true;
  $("#btn-send").disabled = true;
  input.value = ""; autoGrow(input);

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
  const shownText = text + (attachedNames.length ? `\n[附件] ${attachedNames.join(", ")}` : "");
  msgsEl.insertAdjacentHTML("beforeend", messageHtml("user", shownText));
  const replyDiv = document.createElement("div");
  replyDiv.innerHTML = messageHtml("assistant", "", { streaming: true });
  msgsEl.insertAdjacentElement("beforeend", replyDiv.firstChild);
  msgsEl.scrollTop = msgsEl.scrollHeight;
  const bodyEl = msgsEl.lastChild.querySelector(".body");

  let content = "", emotion = null;
  const tools = [];
  try {
    const resp = await fetch(apiUrl("/chat"), {
      method: "POST",
      headers: headers(),
      body: JSON.stringify({ session_id: state.sessionId, content: text, attachment_ids: attachmentIds }),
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
        msgsEl.scrollTop = msgsEl.scrollHeight;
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
    content += `\n[发送失败] ${e.message}`;
    console.error(e);
  }

  // 重绘最终气泡
  const wrap = bodyEl.closest(".msg");
  wrap.outerHTML = messageHtml("assistant", content || "(空)", {
    emotion, tools: tools.length ? tools : null,
  });
  state.sending = false;
  $("#btn-send").disabled = false;
  loadSessions(); refreshTasks(); pingHealth();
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
