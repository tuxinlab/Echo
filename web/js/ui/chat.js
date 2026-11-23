/* 聊天: 消息渲染 / 流式发送(可中断) / 附件(选择/粘贴/拖拽). */
import { api, apiUrl, headers, setUnauthorizedHandler } from "../api.js";
import { $, EMOTION_EMOJI, EMOTION_LABEL, TOOL_LABEL, autoGrow, confirmBox, esc, fmtStamp, md, toast } from "../dom.js";
import { ic } from "../icons.js";
import { readSSE } from "../sse.js";
import { state } from "../store.js";
import { decorateMemBadges } from "./membadges.js";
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
        syncSendButtons();   // 直接赋值不走 input 事件, 手动把发送键点亮
      };
    });
    updateScrollBtn();
    return;
  }
  // 时间戳只在"隔了 10 分钟以上"处出现一次, 避免每句话都顶一行 09:52
  let prevTs = 0;
  el.innerHTML = msgs.map(m => {
    const ts = m.created_at ? new Date(m.created_at).getTime() : 0;
    const stamp = ts && ts - prevTs >= 10 * 60000
      ? `<div class="stamp">${fmtStamp(m.created_at)}</div>` : "";
    if (ts) prevTs = ts;
    return stamp + messageHtml(m.role, m.content, {
      emotion: m.emotion,
      // 以前这里是 `had_tools ? [] : null` —— 传了个空数组, 一条 chip 也渲染不出来,
      // 于是"当场能看到 Echo 操作了待办, 刷新之后就没了"。现在直播与历史用同一份数据。
      tools: m.meta?.tools?.length ? m.meta.tools : null,
      ms: m.meta?.ms || 0,
      interrupted: !!m.meta?.interrupted,
      attachments: m.attachments,
    });
  }).join("");
  decorateMemBadges(el);   // [m:xxxx] 引用标记 → 可确认的记忆徽章(T38)
  scrollBottom(true);
}

/* 空会话落地页: 用一句衬线话开局, 不是一枚上下浮动的图标 —— 玄米的层级靠字号与留白。 */
function emptyChatHtml() {
  const chips = [
    ["note", "帮我记一下…", "帮我记一下："],
    ["cal", "今天有什么安排？", "今天有什么安排？"],
    ["spark", "我最近老提什么？", "我最近老提什么？"],
    ["archive", "整理一下我的待办", "帮我整理一下待办，哪些该优先？"],
  ];
  return `<div class="chat-empty">
    <div class="ce-hi">您只管说，剩下的我记着。</div>
    <div class="hint">不用先想好放哪一类：待办、记忆、日程，或者随手一个链接。</div>
    <div class="chips">${chips.map(([icon, label, q]) =>
      `<button class="chip" data-q="${esc(q)}">${ic(icon, "sm")}<span>${esc(label)}</span></button>`).join("")}</div>
  </div>`;
}

function fileUrl(id) {
  // <img>/<a> 带不了 Authorization 头, 走 require_auth 支持的 ?token= 通道
  const base = apiUrl(`/files/${id}`);
  return state.token ? `${base}?token=${encodeURIComponent(state.token)}` : base;
}

export function messageHtml(role, content, { emotion = null, tools = null, ms = 0, streaming = false, attachments = null, interrupted = false } = {}) {
  const isUser = role === "user";
  const avatar = isUser ? ic("user", "sm") : ic("bubbles", "sm");
  const chips = [];
  // neutral 不值得占一行: "🙂 平常" 是噪声, 只有真带情绪时才标
  if (emotion && emotion !== "neutral")
    chips.push(`<span class="emotion-chip">${EMOTION_EMOJI[emotion] || "🙂"} ${EMOTION_LABEL[emotion] || emotion}</span>`);
  // 打断要标出来: 半句截断的回复不标, 刷新之后看着就像说完了, 用户会以为答案就这么短
  if (interrupted) chips.push(`<span class="tool-chip">已中断</span>`);
  if (tools?.length) {
    for (const t of tools)
      chips.push(`<span class="tool-chip">${esc(TOOL_LABEL[t.name] || t.name)}${t.ok === false ? "(失败)" : ""}</span>`);
    // 耗时只在 Echo 真的动过手时才报: 每条回复都挂一个 "0.6s" 是刷存在感, 不是信息
    if (ms > 0) chips.push(`<span class="tool-chip">${(ms / 1000).toFixed(1)}s</span>`);
  }
  const atts = (attachments || []).map(a =>
    (a.mime || "").startsWith("image/")
      ? `<img class="attach-thumb hist" src="${fileUrl(a.id)}" alt="${esc(a.name || "")}" loading="lazy" title="${esc(a.name || "")}">`
      : `<a class="attach-file" href="${fileUrl(a.id)}" download="${esc(a.name || "attachment")}">${ic("file", "sm")}<span>${esc(a.name || "附件")}</span></a>`
  ).join("");
  const bodyHtml = isUser ? esc(content) : md(content);   // 助手回复走 Markdown(T11)
  // 流式中的空气泡: 先给一行"正在写"的三点呼吸, 首段文字到达时由 delta 分支摘掉
  const thinkLine = (streaming && !content)
    ? `<div class="think-line"><span class="dots"><i></i><i></i><i></i></span><span class="tl-txt">正在写</span></div>` : "";
  const tail = `${atts ? `<div class="att-row">${atts}</div>` : ""}`
    + `${chips.length ? `<div class="meta-row">${chips.join("")}</div>` : ""}`;
  // 正文与尾行之间不能留换行和缩进: .msg .body 是 white-space:pre-wrap(要保留用户自己打的
  // 换行), 模板里的缩进会被当成真空行, 于是三条字的用户气泡会撑出一大片空白。
  return `<div class="msg ${isUser ? "user" : ""}">
    <div class="avatar">${avatar}</div>
    <div class="body ${isUser ? "" : "md"}">${thinkLine}${bodyHtml}${streaming ? '<span class="caret"></span>' : ""}${tail}</div>
  </div>`;
}

/* ---------- 滚动: 只在用户本就贴近底部时跟随(读历史不被流式输出拽走) ---------- */
function nearBottom() {
  const el = $("#messages");
  return el.scrollHeight - el.scrollTop - el.clientHeight < 90;
}

/* 发送键置灰: 没有文字也没有附件时"本来就没东西可发",
   比点下去没反应更清楚。生成中按钮是"停止", 不参与置灰。 */
export function syncSendButtons() {
  const has = !!$("#input").value.trim() || !!state.attachments.length;
  const send = $("#btn-send");
  if (send && !send.classList.contains("stopping")) send.disabled = !has;
  const hsend = $("#h-send");
  if (hsend) hsend.disabled = !$("#h-input").value.trim() && !state.attachments.length;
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
let streamSeq = 0;    // 中断/切会话就 +1: 旧流的回调据此放弃写入, 不再改 sessionId

function setSendUI(generating) {
  const btn = $("#btn-send");
  btn.classList.toggle("stopping", generating);
  btn.innerHTML = generating ? `${ic("stop", "sm")}<span>停止</span>` : `${ic("send", "sm")}<span>发送</span>`;
  state.sending = generating;
  syncSendButtons();
  // 只在生成期间把消息区开成直播区, 读屏才会念出回复; 平时关掉,
  // 否则每次打开历史会话都会把整屏旧消息从头念一遍。
  $("#messages").setAttribute("aria-live", generating ? "polite" : "off");
}

/* 切会话或开新对话前调用: 在飞的回复画到的是即将被替换的视图, 让它先停下.
   UI 归这里管(旧流的 finally 只在自己仍是主人时才动按钮)。 */
export function stopInflight() {
  streamSeq++;
  if (aborter) { try { aborter.abort(); } catch {} aborter = null; }
  setSendUI(false);
}

export async function sendMessage() {
  if (state.sending) { stopInflight(); return; }   // 发送中再点 = 停止生成
  const input = $("#input");
  const text = input.value.trim();
  if ((!text && !state.attachments.length)) return;
  if (!text && state.attachments.length && !(await confirmBox({
    title: "不带文字直接发送附件？",
    body: "Echo 会自己看图/看文件，并判断要不要记下来。",
    ok: "就这样发",
  }))) return;
  input.value = ""; autoGrow(input);   // 立即清空: 附件上传耗时, 不能吞掉用户后续输入

  // 上传附件前就上锁: 上传是 await, 这期间连点两次会重复上传并开出两条流
  setSendUI(true);
  const seq = ++streamSeq;
  // 停止/切会话要能连上传一起取消: 以前 aborter 在流式阶段才建,
  // 上传途中按停止, 剩余附件照样传完再被整个丢掉
  aborter = new AbortController();
  let content = "", emotion = null;
  const tools = [];
  let doneMs = 0;
  let aborted = false;      // 用户按了停止: 落库由后端标 meta.interrupted, 直播这一条要同步标出来
  let statusEl = null;
  try {
    const attachmentIds = [];
    const attachedNames = [];
    for (const a of state.attachments) {
      if (seq !== streamSeq) break;   // 已切走: 别再传剩下的附件, 白费流量
      try {
        const fd = new FormData();
        fd.append("file", a.file);
        const r = await api("/attachments", { method: "POST", body: fd, signal: aborter.signal });
        attachmentIds.push((await r.json()).id);
        attachedNames.push(a.name);
      } catch (e) {
        // 带上原因(415 类型不支持 / 413 超过 20MB 都在后端返回体里), 光报文件名用户不知道为什么发不出去
        if (e.name === "AbortError") break;
        toast(`✗ 附件没传上去(未随消息发送): ${a.name} — ${e.message}`, "no");
        console.error(e);
      }
    }
    // 空文字 + 附件全部没传上去: 后端会 400, 与其发一条注定失败的空消息,
    // 不如留在原地 —— 附件芯片保留(还能重试), 输入框本来就还是空的。
    if (seq === streamSeq && !text && !attachmentIds.length) {
      toast("附件没有传上去, 消息没有发出; 检查网络后重试", "no");
      return;
    }
    if (seq === streamSeq) {
      // 失败的附件不进 [附件] 名单: 名单要和消息实际携带的一致, 否则刷新后气泡对不上
      state.attachments.forEach(a => a.localUrl && URL.revokeObjectURL(a.localUrl));
      state.attachments = [];
      renderAttachRow();
    }
    // 被"停止/切走"接管时不清暂存附件: 取消发送 ≠ 销毁还没发出去的素材(可随下次一起发)

    if (seq !== streamSeq) return;   // 上传期间被"停止/切走"了: 消息没发出去, 气泡也不该画出来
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
        if (seq !== streamSeq) return;   // 用户已切走: 这条流的结果不再影响当前视图
        if (ev.type === "session") {
          state.sessionId = ev.session_id;
        } else if (ev.type === "delta") {
          if (statusEl) { statusEl.remove(); statusEl = null; }
          bodyEl.querySelector(".think-line")?.remove();   // 开始吐字, "正在写"就退场
          content += ev.text;
          let tn = bodyEl.childNodes[0];
          if (!tn || tn.nodeType !== 3) {
            tn = document.createTextNode("");
            bodyEl.insertBefore(tn, bodyEl.firstChild);
          }
          tn.textContent = content;
          scrollBottom();
        } else if (ev.type === "tool") {
          // 与后端 _persist_reply 用同一条判定(ok !== false 即成功), 否则"当场显示成功、
          // 刷新后变成失败"这种分裂会出现; 旧写法把"结果里没有 ok 字段"也算成失败。
          tools.push({ name: ev.name, ok: !(ev.result && ev.result.ok === false) });
        } else if (ev.type === "status") {
          // 后端在抓链接/跑工具时会播报进度, 否则长耗时看着像卡死。
          // 还没吐字就写进"正在写"那一行(省得多一行灰字), 已经开始吐字才另起一行。
          const tl = bodyEl.querySelector(".think-line .tl-txt");
          if (tl) tl.textContent = ev.text || "处理中…";
          else {
            if (!statusEl) {
              statusEl = document.createElement("div");
              statusEl.className = "muted tiny";
              bodyEl.appendChild(statusEl);
            }
            statusEl.textContent = ev.text || "处理中…";
          }
        } else if (ev.type === "emotion") {
          emotion = ev.emotion;
        } else if (ev.type === "done") {
          content = ev.content || content;
          doneMs = ev.ms || 0;
        } else if (ev.type === "error") {
          content += `\n[出错] ${ev.message}`;
        }
      });
    } catch (e) {
      if (e.name === "AbortError") {
        aborted = true;
      } else {
        content += `\n[发送失败] ${e.message}`;
        console.error(e);
      }
    }

    // 重绘最终气泡(助手走 Markdown); 已切走的流不重绘(切回来会重新拉历史)
    if (seq === streamSeq) {
      // 服务端只在收尾时剥离 [[emotion:…]] 标记(见 services/chat.py strip_emotion),
      // 流式期间是原样透传的。中断/出错时前端拿累计原文重绘, 得自己剥一次,
      // 否则点停止的瞬间气泡里漏出原始标记, 刷新后又变干净 —— 前后不一致。
      if (!emotion) {
        const marks = [...content.matchAll(/\[\[emotion:([a-zA-Z_]+)\]\]/g)];
        const last = marks.at(-1)?.[1].toLowerCase();
        if (last && EMOTION_LABEL[last]) emotion = last;
      }
      content = content.replace(/\[\[emotion:[a-zA-Z_]+\]\]/g, "").trimEnd();
      msgEl.closest(".msg").outerHTML = messageHtml("assistant", content || "(空)", {
        emotion, tools: tools.length ? tools : null, ms: doneMs, interrupted: aborted,
      });
      // 重绘后标记回到纯文本, 再装饰一次出徽章(流式期间用户看到的也是裸标记, 此刻才落定)
      decorateMemBadges($("#messages").lastElementChild);
    }
  } finally {
    // 只有仍是"当前这条流"时才收按钮/清中断器: 被 stopInflight 接管过的不能抢它的 UI
    if (seq === streamSeq) {
      if (statusEl) statusEl.remove();
      aborter = null;
      setSendUI(false);
      loadSessions(); refreshTasks(); pingHealth();
      updateScrollBtn();
      // 焦点本来就闲着/在聊天区里才抢回输入框; 用户正在敲待办标题或搜索词时别把字打进聊天框
      const ae = document.activeElement;
      if (ae === document.body || $("#chat-pane")?.contains(ae)) $("#input").focus();
    }
  }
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

/* 待发送附件条: 工作台与首页各有一个容器, 同一份 state.attachments 渲染两处 */
export function renderAttachRow() {
  const html = state.attachments.map((a, i) => {
    const thumb = (a.localUrl && a.mime.startsWith("image/"))
      ? `<img class="attach-thumb" src="${a.localUrl}" alt="${esc(a.name)}">`
      : ic(a.mime.startsWith("image/") ? "image" : "file", "sm");
    return `<span class="attach-chip" data-i="${i}" title="${esc(a.name)} 点击移除">${thumb}<span>${esc(a.name)}</span>${ic("x", "sm")}</span>`;
  }).join("");
  for (const id of ["attach-row", "h-attach-row"]) {
    const el = document.getElementById(id);
    if (!el) continue;
    el.innerHTML = html;
    el.querySelectorAll(".attach-chip").forEach(c => {
      c.onclick = () => {
        const a = state.attachments[+c.dataset.i];
        if (a?.localUrl) URL.revokeObjectURL(a.localUrl);
        state.attachments.splice(+c.dataset.i, 1);
        renderAttachRow();
      };
    });
  }
  syncSendButtons();   // 加了附件, 发送键要亮起来
}

setUnauthorizedHandler((msg) => openSetup(msg));
