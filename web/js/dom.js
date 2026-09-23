/* DOM 小工具与展示常量. */
export const $ = (s) => document.querySelector(s);

export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

export const EMOTION_EMOJI = { happy: "😊", calm: "😌", excited: "🤩", concerned: "🤔", playful: "😜", proud: "🌟", neutral: "🙂" };
export const TOOL_LABEL = { create_task: "新建待办", list_tasks: "查看待办", update_task: "更新待办" };

/* 到期判断单独导出: 之前靠 fmtDue() 返回值是否以 "⚠" 开头来推断逾期,
   换图标方案后那个前缀没了 —— 用显式判断, 不再嗅探字符串。 */
export const isOverdue = iso => !!iso && new Date(iso) < new Date();

export function fmtDue(iso) {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const over = d < now;
  const sameYear = d.getFullYear() === now.getFullYear();
  const s = `${sameYear ? "" : d.getFullYear() + "/"}${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  return over ? `逾期 ${s}` : s;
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

/* 会话分组用: 按"日历日"切, 不是滚动的 24 小时——
   凌晨两点回看昨晚的对话, 那一档仍然叫"昨天"才对得上人的直觉。 */
export function dayBucket(iso) {
  if (!iso) return "更早";
  const day = x => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const d = new Date(iso), now = new Date();
  if (Number.isNaN(d.getTime())) return "更早";
  const diff = Math.round((day(now) - day(d)) / 86400000);
  if (diff <= 0) return "今天";
  if (diff === 1) return "昨天";
  return "更早";
}

/* ---------- 加载态: 骨架屏 + 就地错误 ----------
   骨架与真实卡片同形(同样的行高/圆角/底色), 数据到达前先在原位占好;
   比转圈靠谱——用户要的是"这里会长出什么", 不是一个原地打圆的圈。
   只在面板"还什么都没有"时铺: 否则每次搜索/刷新都先闪一片灰条, 比没有更烦。 */
const SK_WIDTHS = [52, 68, 40, 60];
export function showSkeleton(el, rows = 3, kind = "") {
  if (el.childElementCount) return false;
  el.innerHTML = `<div class="sk${kind ? " " + kind : ""}">${Array.from({ length: rows }, (_, i) =>
    `<div class="sk-row"><i style="width:${SK_WIDTHS[i % SK_WIDTHS.length]}%"></i><i class="tail"></i></div>`
  ).join("")}</div>`;
  return true;
}

/* 请求失败时不留一张永远在脉的骨架; 切到别的页面再回来即可重试 */
export function showLoadError(el, err) {
  if (!el.querySelector(".sk")) return;
  el.innerHTML = `<div class="empty">连不上后端: ${esc(err?.message || "请求失败")}<br>切到别的页面再回来可以重试</div>`;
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

/* ---------- 应用内对话框: 替换原生 alert/confirm/prompt ----------
   原生弹窗不吃主题(深色界面里甩出一个系统白框很割裂), 也没法把"这条不可恢复"
   的代价说清楚。这里给一套同视觉语言的替代: Enter 确认 / Esc 取消 / 点遮罩取消。 */
function dialog({ title, body, value = "", ok = "确定", cancel = "取消", danger = false, hasInput = false }) {
  return new Promise(resolve => {
    const prev = document.activeElement;
    const layer = document.createElement("div");
    layer.className = "dialog";
    layer.innerHTML = `<div class="dialog-card" role="dialog" aria-modal="true">
      <b>${esc(title)}</b>
      ${body ? `<p>${esc(body)}</p>` : ""}
      ${hasInput ? `<input class="dialog-input" value="${esc(value)}">` : ""}
      <div class="dialog-ops">
        <button class="btn" data-x="cancel">${esc(cancel)}</button>
        <button class="btn ${danger ? "danger" : "primary"}" data-x="ok">${esc(ok)}</button>
      </div>
    </div>`;
    document.body.appendChild(layer);
    const input = layer.querySelector(".dialog-input");
    const okBtn = layer.querySelector('[data-x="ok"]');
    const done = result => {
      document.removeEventListener("keydown", onKey, true);
      layer.remove();
      if (prev && prev.focus) prev.focus();
      resolve(result);
    };
    const onKey = e => {
      if (e.key === "Escape") { e.preventDefault(); done(hasInput ? null : false); }
      else if (e.key === "Enter" && (!hasInput || e.target !== input || input.value.trim())) {
        e.preventDefault(); done(hasInput ? input.value.trim() : true);
      }
    };
    document.addEventListener("keydown", onKey, true);
    layer.querySelectorAll("button").forEach(b => {
      b.onclick = () => done(b.dataset.x === "ok" ? (hasInput ? input.value.trim() : true) : (hasInput ? null : false));
    });
    layer.onclick = e => { if (e.target === layer) done(hasInput ? null : false); };
    if (input) { input.focus(); input.select(); } else okBtn.focus();
  });
}

export const confirmBox = opts => dialog({ hasInput: false, ...opts });
export const promptBox = opts => dialog({ hasInput: true, ok: "保存", ...opts });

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

/* 折叠正文: 点一下展开全文, 再点收回。委托在 document 上只绑一次, 面板 innerHTML 重渲染不用重绑。
   只认 .long.toggle —— 今日/首页那些行整行是可点的, 不该再叠一层"点字展开"。 */
export function initClampToggle() {
  document.addEventListener("click", (e) => {
    const el = e.target.closest?.(".long.toggle");
    if (!el || e.target.closest("button, a, select, input, img")) return;
    el.classList.toggle("open");
    el.title = el.classList.contains("open") ? "再点收回" : "点开展看全文";
  });
}
