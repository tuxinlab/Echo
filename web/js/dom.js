/* DOM 小工具与展示常量. */
export const $ = (s) => document.querySelector(s);

export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

export const EMOTION_EMOJI = { happy: "😊", calm: "😌", excited: "🤩", concerned: "🤔", playful: "😜", proud: "🌟", neutral: "🙂" };
export const TOOL_LABEL = { create_task: "新建待办", list_tasks: "查看待办", update_task: "更新待办" };

export function fmtDue(iso) {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const over = d < now;
  const sameYear = d.getFullYear() === now.getFullYear();
  const s = `${sameYear ? "" : d.getFullYear() + "/"}${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  return over ? `⚠ ${s}` : s;
}

/* 相对时间: 会话列表/记忆卡片用, "刚刚 / 5 分钟前 / 昨天 / 3/12" */
export function fmtRel(iso) {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const mins = Math.floor((now - d) / 60000);
  if (mins < 1) return "刚刚";
  if (mins < 60) return `${mins} 分钟前`;
  const hours = Math.floor(mins / 60);
  if (hours < 24 && d.toDateString() === now.toDateString()) return `${hours} 小时前`;
  const yest = new Date(now); yest.setDate(now.getDate() - 1);
  if (d.toDateString() === yest.toDateString()) return "昨天";
  const sameYear = d.getFullYear() === now.getFullYear();
  return sameYear ? `${d.getMonth() + 1}/${d.getDate()}` : `${d.getFullYear()}/${d.getMonth() + 1}/${d.getDate()}`;
}

export function autoGrow(ta) {
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight, 160) + "px";
}

/* ---------- 轻量 Markdown 渲染(零依赖, T11) ----------
   助手回复按有限 Markdown 渲染: 代码块/行内码/标题/粗斜体/链接/
   列表/引用/分隔线/表格。安全性: 全部文本先 esc 再插入标签,
   链接只允许 http(s) 且强制新窗口 + noopener。 */
const CODE_PLACEHOLDER = "\u0000";

function mdInline(s) {
  s = esc(s);
  const codes = [];
  s = s.replace(/`([^`\n]+)`/g, (_, c) => {
    codes.push(c);
    return `${CODE_PLACEHOLDER}${codes.length - 1}${CODE_PLACEHOLDER}`;
  });
  s = s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<em>$2</em>");
  s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  s = s.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g,
    '$1<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>');
  s = s.replace(new RegExp(`${CODE_PLACEHOLDER}(\\d+)${CODE_PLACEHOLDER}`, "g"),
    (_, i) => `<code>${codes[+i]}</code>`);
  return s;
}

function splitRow(line) {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(c => c.trim());
}

export function md(src) {
  const lines = String(src ?? "").replace(/\r\n?/g, "\n").split("\n");
  const out = [];
  let para = [];
  const flush = () => {
    if (para.length) out.push(`<p>${para.map(mdInline).join("<br>")}</p>`);
    para = [];
  };
  for (let i = 0; i < lines.length; ) {
    const line = lines[i];
    if (/^\s*```/.test(line)) {                       // 围栏代码块
      flush();
      const lang = line.trim().slice(3).trim();
      const buf = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) { buf.push(lines[i]); i++; }
      i++;                                            // 跳过收尾 ```
      out.push(`<pre class="code"><code>${esc(buf.join("\n"))}</code></pre>`);
      continue;
    }
    if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { flush(); out.push("<hr>"); i++; continue; }
    const h = line.match(/^(#{1,4})\s+(.*)$/);        // 标题(降两级, 气泡内不抢页面主标题)
    if (h) {
      flush();
      const lv = Math.min(h[1].length + 2, 6);
      out.push(`<h${lv}>${mdInline(h[2])}</h${lv}>`);
      i++; continue;
    }
    if (/^\s*>/.test(line)) {                         // 引用
      flush();
      const buf = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) {
        buf.push(lines[i].replace(/^\s*>\s?/, "")); i++;
      }
      out.push(`<blockquote>${buf.map(mdInline).join("<br>")}</blockquote>`);
      continue;
    }
    if (/^\s*[-*+]\s+/.test(lines[i]) || /^\s*\d+[.)]\s+/.test(lines[i])) {  // 列表
      flush();
      const ordered = /^\s*\d+[.)]\s+/.test(lines[i]);
      const re = ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*+]\s+/;
      const items = [];
      while (i < lines.length && re.test(lines[i])) { items.push(lines[i].replace(re, "")); i++; }
      out.push(`<${ordered ? "ol" : "ul"}>${items.map(x => `<li>${mdInline(x)}</li>`).join("")}</${ordered ? "ol" : "ul"}>`);
      continue;
    }
    if (line.includes("|") && i + 1 < lines.length &&     // 表格(第二行是 |---|---|)
        /^\s*\|?[\s:|-]*-[\s:|-]*\|?\s*$/.test(lines[i + 1]) &&
        lines[i + 1].includes("-")) {
      flush();
      const head = splitRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        rows.push(splitRow(lines[i])); i++;
      }
      out.push(`<table><thead><tr>${head.map(c => `<th>${mdInline(c)}</th>`).join("")}</tr></thead>` +
        `<tbody>${rows.map(r => `<tr>${r.map(c => `<td>${mdInline(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
      continue;
    }
    if (!line.trim()) { flush(); i++; continue; }
    para.push(line);
    i++;
  }
  flush();
  return out.join("");
}

/* 按钮异步反馈: 执行期间置灰防重复点击并显示忙碌文案, 结束恢复;
   fn 抛错时右下角 toast 报错并返回 false, 成功返回 true. */
export async function withBusy(btn, fn, busyLabel = "处理中…") {
  if (!btn || btn.disabled) return false;
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = busyLabel;
  try {
    await fn();
    return true;
  } catch (e) {
    toast(`✗ ${e.message || e}`, "no");
    return false;
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
}

/* 轻提示: 右下角浮现, 2.6s 自动消失(kind: ok 绿 / no 红 / 空=中性) */
export function toast(msg, kind = "") {
  let box = document.getElementById("toast-box");
  if (!box) {
    box = document.createElement("div");
    box.id = "toast-box";
    document.body.appendChild(box);
  }
  const t = document.createElement("div");
  t.className = `toast ${kind}`;
  t.textContent = msg;
  box.appendChild(t);
  requestAnimationFrame(() => t.classList.add("show"));
  setTimeout(() => {
    t.classList.remove("show");
    setTimeout(() => t.remove(), 300);
  }, 2600);
}

/* 图片灯箱: 点击大图查看, 再点任意处关闭. 事件委托, 内容动态渲染也能用. */
export function initLightbox() {
  const box = document.createElement("div");
  box.id = "lightbox";
  box.innerHTML = '<img alt="">';
  box.hidden = true;
  document.body.appendChild(box);
  const img = box.querySelector("img");
  box.onclick = () => { box.hidden = true; img.src = ""; };
  document.addEventListener("click", (e) => {
    const t = e.target;
    if (t instanceof HTMLImageElement && t.closest("#messages") && t.naturalWidth > 80) {
      e.preventDefault();
      img.src = t.src;
      box.hidden = false;
    }
  });
}
