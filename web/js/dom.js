/* DOM 小工具与展示常量. */
import { t } from "./i18n.js";

export const $ = (s) => document.querySelector(s);

export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

export const EMOTION_EMOJI = { happy: "😊", calm: "😌", excited: "🤩", concerned: "🤔", playful: "😜", proud: "🌟", neutral: "🙂" };
/* 情绪词也要说人话: 之前直接把后端的 key 拼在 emoji 后面, 界面上会露出 "proud" 这种英文标记.
   T53: 走 i18n(英文界面显示 Happy/Calm/…), key 本身仍是后端协议值, 不翻译. */
export const EMOTION_LABEL = { happy: "开心", calm: "平静", excited: "来劲", concerned: "有点在意",
  playful: "调皮", proud: "得意", neutral: "平常" };
/* 工具名要翻成人话再上界面: 只有三个有译名的时候, 后端另外七个工具一被调用,
   气泡底下就直接印出 recall / add_event 这种内部标识符。
   新增工具请同时补这里 —— tests/test_web_assets.py 会拿 tools.py 的真实名单对账。
   T53: 值为语言表 key(不再硬编码中文), 调用处用 toolLabel(name) 取当前语言。 */
export const TOOL_LABEL = {
  create_task: "tool.create_task", list_tasks: "tool.list_tasks", update_task: "tool.update_task",
  remember: "tool.remember", recall: "tool.recall", trends: "tool.trends", forget: "tool.forget",
  profiles: "tool.profiles", list_memories: "tool.list_memories", memory_action: "tool.memory_action",
  add_event: "tool.add_event", list_events: "tool.list_events", delete_event: "tool.delete_event",
  design_pet: "tool.design_pet", draft_pet_prompt: "tool.draft_pet_prompt",
};
export const toolLabel = (name) => TOOL_LABEL[name] ? t(TOOL_LABEL[name]) : name;
export const emotionLabel = (k) => EMOTION_LABEL[k] ? t(`emotion.${k}`) : k;

/* 到期判断单独导出: 之前靠 fmtDue() 返回值是否以 "⚠" 开头来推断逾期,
   换图标方案后那个前缀没了 —— 用显式判断, 不再嗅探字符串。 */
export const isOverdue = iso => !!iso && new Date(iso) < new Date();

export function fmtDue(iso) {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const over = d < now;
  const sameYear = d.getFullYear() === now.getFullYear();
  const s = `${sameYear ? "" : d.getFullYear() + "/"}${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  return over ? t("common.overdue", { d: s }) : s;
}

/* 相对时间: 会话列表/记忆卡片用 —— ZCode 的紧凑刻度: 刚刚 / {m}分 / {h}小时 / {d}天.
   旧会话不再显示绝对日期: 日历坐标交给侧栏分组标题(今天/昨天/…/上月), 行内只报"多久了". */
export function fmtRel(iso) {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const mins = Math.max(0, Math.floor((now - d) / 60000));
  if (mins < 1) return t("common.justNow");
  if (mins < 60) return t("common.min", { n: mins });
  if (mins < 1440) return t("common.hour", { n: Math.floor(mins / 60) });
  return t("common.day", { n: Math.floor(mins / 1440) });
}

/* 会话分组用: 按"日历日"切, 不是滚动的 24 小时——
   凌晨两点回看昨晚的对话, 那一档仍然叫"昨天"才对得上人的直觉。
   桶取 ZCode 的刻度: 今天/昨天/{N}天前(≤3)/本周/上周/本月/上月/更早,
   按新旧单调排列, 与 updated_at 倒序的列表天然同向, 相邻去重即是分组。 */
export function dayBucket(iso) {
  if (!iso) return t("sessions.dayBucket.earlier");
  const day = x => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const d = new Date(iso), now = new Date();
  if (Number.isNaN(d.getTime())) return t("sessions.dayBucket.earlier");
  const diff = Math.round((day(now) - day(d)) / 86400000);
  if (diff <= 0) return t("sessions.dayBucket.today");
  if (diff === 1) return t("sessions.dayBucket.yesterday");
  if (diff <= 3) return t("common.daysAgo", { n: diff });
  const weekStart = x => { const t = new Date(x); t.setDate(t.getDate() - ((t.getDay() + 6) % 7)); return day(t); };   // 周一起
  const monthStart = x => new Date(x.getFullYear(), x.getMonth(), 1).getTime();
  if (day(d) >= weekStart(now)) return t("sessions.dayBucket.thisWeek");
  if (day(d) >= weekStart(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 7))) return t("sessions.dayBucket.lastWeek");
  if (day(d) >= monthStart(now)) return t("sessions.dayBucket.thisMonth");
  if (day(d) >= monthStart(new Date(now.getFullYear(), now.getMonth() - 1, 1))) return t("sessions.dayBucket.lastMonth");
  return t("sessions.dayBucket.earlier");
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
  el.innerHTML = `<div class="empty">${t("dom.disconnected", { msg: esc(err?.message || t("err.requestFailed")) })}<br>${t("dom.retryHint")}</div>`;
}

/* 会话里的时间戳: 同一小时内的连续对话不必反复标时间,
   所以只在"距上一条 ≥10 分钟"或跨天时出现一次(格式随之带上日期)。 */
export function fmtStamp(iso) {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  if (Number.isNaN(d.getTime())) return "";
  const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  const day = x => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day(now) - day(d)) / 86400000);
  if (diff <= 0) return hm;
  if (diff === 1) return t("dom.yesterday", { hm });
  const md = `${d.getMonth() + 1}月${d.getDate()}日`;
  return (d.getFullYear() === now.getFullYear() ? md : `${d.getFullYear()}年${md}`) + " " + hm;
}

/* 自增高: 跟着内容长到上限, 再长就在框内滚. 上限与 #input 的 max-height 保持一致
   (240px ≈ 11 行), 否则一处先截断另一处白留空间. */
export const GROW_MAX = 240;

export function autoGrow(ta) {
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight, GROW_MAX) + "px";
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

/* 把一串扁平的列表行按缩进建成嵌套 <ul>/<ol>。
   旧写法有两处失真: 所有层级被拍平成一个列表(模型写的"父项 + 缩进子项"结构丢了),
   以及有序列表固定从 1 编号(模型续着上文写 3./4./5. 会被显示成 1./2./3.)。
   cur 是共享游标; 同级换了标记类型就收尾, 让调用方另起一个列表。 */
function listHtml(run, cur) {
  const base = run[cur.i].indent;
  const ordered = run[cur.i].num;
  const start = run[cur.i].start;
  const lis = [];
  while (cur.i < run.length && run[cur.i].indent >= base) {
    const it = run[cur.i];
    if (it.indent === base && it.num !== ordered) break;
    if (it.indent > base) {
      if (lis.length) { lis[lis.length - 1].kids += listHtml(run, cur); continue; }
      // 首条就带缩进: 没有可挂靠的父项, 就地当本级处理(缩进写歪的模型输出)
    }
    lis.push({ html: `<li>${mdInline(it.text)}`, kids: "" });
    cur.i++;
  }
  const tag = ordered ? "ol" : "ul";
  const attr = ordered && start > 1 ? ` start="${start}"` : "";
  return `<${tag}${attr}>${lis.map(x => x.html + x.kids + "</li>").join("")}</${tag}>`;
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
    const h = line.match(/^(#{1,6})\s+(.*)$/);         // 标题(降两级, 气泡内不抢页面主标题)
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
    const li = lines[i].match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);   // 列表
    if (li) {
      flush();
      const run = [];
      while (i < lines.length) {
        const m = lines[i].match(/^(\s*)([-*+]|\d+[.)])\s+(.*)$/);
        if (!m) break;
        run.push({
          indent: m[1].replace(/\t/g, "  ").length,
          num: /^\d/.test(m[2]),
          start: +(m[2].match(/\d+/) || [1])[0],
          text: m[3],
        });
        i++;
      }
      const cur = { i: 0 };
      let html = "";
      while (cur.i < run.length) html += listHtml(run, cur);
      out.push(html);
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
export async function withBusy(btn, fn, busyLabel = null) {
  busyLabel = busyLabel || t("common.processing");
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
let dlgSeq = 0;
function dialog({ title, body, value = "", ok = null, cancel = null, danger = false, hasInput = false }) {
  ok = ok || t("common.ok"); cancel = cancel || t("common.cancel");
  return new Promise(resolve => {
    const prev = document.activeElement;
    const uid = `dlg${++dlgSeq}`;   // 标题/正文要有 id, 否则读屏只知道"有个对话框"不知道说的什么
    const layer = document.createElement("div");
    layer.className = "dialog";
    layer.innerHTML = `<div class="dialog-card" role="dialog" aria-modal="true"
      aria-labelledby="${uid}-t" ${body ? `aria-describedby="${uid}-b"` : ""}>
      <b id="${uid}-t">${esc(title)}</b>
      ${body ? `<p id="${uid}-b">${esc(body)}</p>` : ""}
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
export const promptBox = opts => dialog({ hasInput: true, ok: t("common.save"), ...opts });

/* 轻提示: 右下角浮现, 2.6s 自动消失(kind: ok 绿 / no 红 / 空=中性) */
export function toast(msg, kind = "") {
  let box = document.getElementById("toast-box");
  if (!box) {
    box = document.createElement("div");
    box.id = "toast-box";
    box.setAttribute("role", "status");           // 读屏才会念出"已确认属实"这类反馈
    box.setAttribute("aria-live", "polite");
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

/* 只有图标没有文字的按钮, 读屏软件取不到名字 —— title 在触屏上不可见,
   部分读屏软件也根本不播报。这里统一把 title 镜像成 aria-label。
   用观察者兜住动态渲染: 面板每次 innerHTML 重画、theme.js 改 title 都会自动跟上,
   新增按钮不必各自记得写 aria-label。 */
const NAMED = "button, a[href], [role='button']";

function labelOne(el) {
  if (!el.matches?.(NAMED)) return;
  const t = el.getAttribute("title");
  if (!t || el.textContent.trim()) return;      // 有可见文字就用文字, 别覆盖
  if (el.getAttribute("aria-label") === t) return;
  el.setAttribute("aria-label", t);
}

export function labelIconButtons(root = document) {
  labelOne(root);
  root.querySelectorAll?.(NAMED).forEach(labelOne);
}

export function initIconLabels() {
  labelIconButtons(document);
  new MutationObserver(muts => {
    for (const m of muts) {
      if (m.type === "attributes") { labelOne(m.target); continue; }
      for (const n of m.addedNodes) if (n.nodeType === 1) labelIconButtons(n);
    }
  }).observe(document.body, {
    childList: true, subtree: true, attributes: true, attributeFilter: ["title"],
  });
}

/* 折叠正文: 点一下展开全文, 再点收回。委托在 document 上只绑一次, 面板 innerHTML 重渲染不用重绑。
   只认 .long.toggle —— 今日/首页那些行整行是可点的, 不该再叠一层"点字展开"。 */
export function initClampToggle() {
  document.addEventListener("click", (e) => {
    const el = e.target.closest?.(".long.toggle");
    if (!el || e.target.closest("button, a, select, input, img")) return;
    el.classList.toggle("open");
    el.title = el.classList.contains("open") ? t("dom.clampClose") : t("dom.clampOpen");
  });
}
