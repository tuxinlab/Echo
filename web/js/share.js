/* T6 手机投递通道: 系统分享 → 本页 → 落入「Echo 提醒」会话.
   复用既有 /api/sessions 与 /api/chat(链接自动抓正文摘要, 助手可顺手建待办),
   服务端零改动; 鉴权用主应用同一份 localStorage 令牌. */
const $ = (id) => document.getElementById(id);
const qs = new URLSearchParams(location.search);
const INBOX_TITLE = "Echo 提醒";

/* 分享载荷: PWA share_target(POST multipart) 的文件只能由 SW 读出,
   SW 暂存 Cache 后 303 回 ?shared=1, 这里取走; 兼容直接带查询参数打开. */
let payload = { title: qs.get("title") || "", text: qs.get("text") || "", url: qs.get("url") || "", files: [] };

async function takeStash() {
  try {
    const cache = await caches.open("echo-share");
    const hit = await cache.match("share-payload");
    if (!hit) return;
    const data = await hit.json();
    await cache.delete("share-payload");
    for (const f of data.files || []) {
      const r = await cache.match(f.key);
      if (r) { f.blob = await r.blob(); await cache.delete(f.key); }
    }
    payload = { title: data.title || "", text: data.text || "", url: data.url || "", files: data.files || [] };
  } catch (_) { /* 暂存损坏按无载荷处理 */ }
}

const backend = () => localStorage.getItem("echo_backend") || "";
const authToken = () => localStorage.getItem("echo_token") || "";
const authHeaders = (json = false) => {
  const h = json ? { "Content-Type": "application/json" } : {};
  const t = authToken();
  if (t) h["Authorization"] = `Bearer ${t}`;
  return h;
};

function needSetup() {
  $("in-backend").value = backend();
  $("setup").hidden = false;
  $("status").textContent = "先填一次后端地址与令牌(与主应用一致)";
  $("status").className = "";
}

function showStatus(text, cls) {
  $("status").textContent = text;
  $("status").className = cls || "";
}

async function findInboxSession() {
  const r = await fetch(`${backend()}/api/sessions`, { headers: authHeaders() });
  if (r.status === 401) throw Object.assign(new Error("令牌无效"), { auth: true });
  if (!r.ok) throw new Error(`会话列表 ${r.status}`);
  const list = await r.json();
  const hit = list.find((s) => s.title === INBOX_TITLE);
  if (hit) return hit.id;
  const c = await fetch(`${backend()}/api/sessions`, {
    method: "POST", headers: authHeaders(true), body: JSON.stringify({ title: INBOX_TITLE }),
  });
  if (!c.ok) throw new Error(`建会话失败 ${c.status}`);
  return (await c.json()).id;
}

async function readSSE(r, onDelta) {
  const reader = r.body.getReader();
  const dec = new TextDecoder();
  let buf = "", final = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const block = buf.slice(0, i); buf = buf.slice(i + 2);
      for (const line of block.split("\n")) {
        if (!line.startsWith("data: ")) continue;
        let ev = null;
        try { ev = JSON.parse(line.slice(6)); } catch (_) { /* 非 JSON 行忽略 */ }
        if (!ev) continue;
        // 错误事件要独立于 JSON 解析抛出: 以前和 parse 在同一个 try 里,
        // 被上面那个"忽略坏行"的 catch 一起吞了 —— 后端对话失败, 页面照样显示"已存入"
        if (ev.type === "delta" && ev.text) { final += ev.text; onDelta(final); }
        if (ev.type === "done") final = ev.content || final;
        if (ev.type === "error") throw new Error(ev.message || "对话失败");
      }
    }
  }
  return final;
}

function appendStatus(text) {
  $("status").textContent = `${$("status").textContent} ${text}`.trim();
}

async function deliver() {
  const files = (payload.files || []).filter((f) => f.blob);
  const hasText = !!(payload.title || payload.text || payload.url);
  if (!hasText && !files.length) {
    showStatus("这次分享没有可投递的内容", "no");
    $("preview").textContent = "若刚更新过 Echo，先打开一次主应用让组件就位，再重新分享";
    return;
  }
  if (!authToken()) { needSetup(); return; }
  showStatus("正在投递…");
  try {
    const sid = await findInboxSession();
    // 先传文件(服务端白名单: 图片(不含SVG)/txt/pdf, 单个 ≤20MB)
    const ids = [];
    for (const f of files) {
      const fd = new FormData();
      fd.append("file", new File([f.blob], f.name || "shared-file", { type: f.mime || "application/octet-stream" }));
      const up = await fetch(`${backend()}/api/attachments`, { method: "POST", headers: authHeaders(), body: fd });
      if (!up.ok) { appendStatus(`⚠ ${f.name || "文件"} 未收下(${up.status})`); continue; }
      ids.push(((await up.json()) || {}).id);
    }
    if (!hasText && !ids.length) { showStatus("文件类型 Echo 还收不了(仅图片/txt/pdf)", "no"); return; }
    const content = [payload.title, payload.text, payload.url].filter(Boolean).join("\n")
      || `（分享了 ${ids.length} 个文件）`;
    const r = await fetch(`${backend()}/api/chat`, {
      method: "POST", headers: authHeaders(true),
      body: JSON.stringify({ session_id: sid, content, attachment_ids: ids }),
    });
    if (r.status === 401) throw Object.assign(new Error("令牌无效"), { auth: true });
    if (!r.ok) throw new Error((await r.text()).slice(0, 160) || `HTTP ${r.status}`);
    const reply = await readSSE(r, (t) => { $("reply").textContent = t; });
    showStatus("✓ 已存入「Echo 提醒」", "ok");
    if (reply) $("reply").textContent = reply;
  } catch (err) {
    if (err.auth) { needSetup(); return; }
    showStatus(`✗ ${err.message}`, "no");
  }
}

$("btn-save").onclick = () => {
  // 去尾斜杠: 拼出 https://host//api/... 会 404(主应用与桌宠的入口都有这道处理)
  localStorage.setItem("echo_backend", $("in-backend").value.trim().replace(/\/+$/, ""));
  localStorage.setItem("echo_token", $("in-token").value.trim());
  $("setup").hidden = true;
  deliver();
};

(async () => {
  if (qs.get("shared") === "1") await takeStash();
  else if (qs.get("shared") === "0") $("status").textContent = "分享载荷处理失败, 请重试";
  const textBits = [payload.title, payload.text, payload.url].filter(Boolean).join("\n");
  const names = (payload.files || []).map((f) => f.name || "文件");
  $("preview").textContent = [textBits, ...names].filter(Boolean).join("\n")
    || "(没有可投递的内容)";
  deliver();
})();
