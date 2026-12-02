/* Today 首页(L2「案头」): 打开即是它。只回答"我现在需要知道什么", 不做统计看板。
   左边台面 = Capture + 今天真正重要的三件; 右边记事 = 我替你记着 / 最近在想 / 卡住了。
   数据全部复用工作台已有的 /today, 不新增后端接口。 */
import { api } from "../api.js";
import { $, autoGrow, esc, showLoadError, showSkeleton, toast } from "../dom.js";
import { ic } from "../icons.js";
import { state } from "../store.js";
import { addAttachmentFile, renderAttachRow, sendMessage, syncSendButtons } from "./chat.js";

const MAX_MATTER = 3;   // 首页只摊三件, 其余明确说"还有 N 件"

function greeting() {
  const h = new Date().getHours();
  if (h < 5) return "还没睡。";
  if (h < 11) return "早上好。";
  if (h < 14) return "中午好。";
  if (h < 18) return "下午好。";
  return "晚上好。";
}

const isLate = t => !!t.due_at && new Date(t.due_at) < new Date();
const at = t => new Date(t.due_at || 8e15).getTime();

/* 逾期优先, 其次延后次数, 再次到期时间 */
function topMatters(tasks) {
  return [...tasks].sort((a, b) =>
    (isLate(b) - isLate(a)) || ((b.snooze_count || 0) - (a.snooze_count || 0)) || at(a) - at(b)
  ).slice(0, MAX_MATTER);
}

function fmtWhen(iso) {
  if (!iso) return "不赶";
  const d = new Date(iso), now = new Date();
  if (d < now) {
    // 逾期不足一天报小时/分钟, 不然刚过点 5 分钟就谎报"已延 1 天"
    const mins = Math.max(1, Math.floor((now - d) / 60000));
    if (mins < 60) return `已延 ${mins} 分钟`;
    if (mins < 1440) return `已延 ${Math.floor(mins / 60)} 小时`;
    return `已延 ${Math.floor(mins / 1440)} 天`;
  }
  if (d.toDateString() === now.toDateString()) {
    return `今天 ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }
  return `${d.getMonth() + 1}/${d.getDate()}`;
}

function renderMatter(tasks) {
  const el = $("#h-matter");
  if (!tasks.length) {
    el.innerHTML = `<div class="hblk-h"><h2>今天</h2></div>
      <div class="hfirst"><p>今天没有必须做的事。要不要把最近一直提起的那个想法，排一件进去？</p>
      <button class="btn ghost small" data-go="tasks">看看所有待办</button></div>`;
    return;
  }
  const top = topMatters(tasks), rest = tasks.length - top.length;
  // 只把"最该看的那一件"标红, 其余逾期项保持普通灰度 —— 一片红等于没有重点
  const worst = top.length && isLate(top[0]) ? top[0].id : null;
  el.innerHTML = `<div class="hblk-h"><h2>今天真正重要的</h2>
      <span class="sub">三件，不是全部</span></div>
    <div class="hrows">${top.map(t => `
      <div class="hrow${t.id === worst ? " late" : (isLate(t) ? " overdue" : "")}"
           data-task="${t.id}" title="点开工作台处理它">
        <button class="tick" data-done="${t.id}" title="做完了"
          aria-label="完成「${esc(t.title)}」">${ic("check", "sm")}</button>
        <span class="rt">${esc(t.title)}</span>
        <span class="when mono">${esc(fmtWhen(t.due_at))}</span>
      </div>`).join("")}</div>
    ${rest > 0 ? `<div class="hrest">另外 ${rest} 件今天不一定做，
      <button class="hint" data-go="tasks">我替你看着</button></div>` : ""}`;
}

/* 我替你记着 = 最久没动的旧想法(T34 意图生命周期); 返回是否真有内容 */
function renderRemember(longago) {
  const el = $("#h-remember"), m = longago[0];
  if (!m) {
    el.innerHTML = `<div class="hblk-h"><h2>我替你记着</h2></div>
      <div class="hempty">还没有搁置已久的事。等你说过什么没做的，我会放到这里。</div>`;
    return false;
  }
  el.innerHTML = `<div class="hblk-h"><h2>我替你记着</h2></div>
    <div class="remember">${ic("spark", "sm spark")}
      <div class="ago mono">${esc((m.updated_at || "").slice(0, 10) || "很久以前")} 说起过</div>
      <div class="said">「${esc(m.content)}」</div>
      <div class="why">这件事后来一直没有进入计划。</div>
      <div class="ops">
        <button class="btn primary" data-intent="revive" data-id="${m.id}">现在安排</button>
        <button class="btn" data-intent="shelve" data-id="${m.id}">暂时放下</button>
      </div>
    </div>`;
  return true;
}

function renderThink(intentions) {
  const el = $("#h-think");
  if (!intentions.length) {
    el.innerHTML = `<div class="hblk-h"><h2>最近一直在想</h2></div>
      <div class="hempty">还没有反复出现的话题。多聊几次，我会开始看出你在往哪儿想。</div>`;
    return false;
  }
  el.innerHTML = `<div class="hblk-h"><h2>最近一直在想</h2></div>
    ${intentions.slice(0, 3).map(m => `
      <div class="note" data-jump="memories" title="到记忆里看这条">${esc(m.content)}
        <span class="t">提起 ${m.mention_count || 1} 次</span></div>`).join("")}`;
  return true;
}

/* 卡住了 = 连延 N 次以上的那件(后端 nudge) */
function renderStalled(nudge) {
  const el = $("#h-stalled");
  if (!nudge) {
    el.innerHTML = `<div class="hblk-h"><h2>卡住了</h2></div>
      <div class="hempty">没有一件事被反复推后。</div>`;
    return false;
  }
  el.innerHTML = `<div class="hblk-h"><h2>卡住了</h2></div>
    <div class="note bad">${esc(nudge.title)}
      <span class="t">已经延后 ${nudge.snooze_count || 0} 次 · 要不要拆小一点</span></div>
    <div class="ops">
      <button class="btn primary" data-done="${nudge.id}">今天先做掉</button>
      <button class="btn" data-go="tasks">换个时间</button>
    </div>`;
  return true;
}

/* AI 日计划(planner 当天落盘): 有就贴在问候语下面, 没有就留空 */
function renderPlan(plan) {
  const el = $("#h-plan");
  if (!el) return;
  const top = (plan && plan.top) || [];
  if (!top.length && !(plan && plan.note)) { el.innerHTML = ""; el.hidden = true; return; }
  el.hidden = false;
  el.innerHTML = `${ic("spark", "sm")}<span>${esc(top.join(" → ") || plan.note)}</span>`;
}

/* 日程(近 7 天): 时间事实与待办分轨, 但"今天几点要开会"同样属于"我现在需要知道什么".
   首页原来只有待办, 日程只在工作台的今日面板里 —— 首页反而漏了最硬的时间点。 */
function renderEvents(events) {
  const el = $("#h-events");
  if (!el) return;
  if (!events.length) { el.innerHTML = ""; el.hidden = true; return; }
  el.hidden = false;
  const now = new Date();
  const today = now.toDateString();
  const CYCLE = { weekly: "每周", monthly: "每月", yearly: "每年" };
  // 今天的排前面, 别的按时间往后 —— "今天几点要开会"是首页要回答的第一件事
  const sorted = [...events].sort((a, b) => {
    const ta = new Date(a.at).toDateString() === today ? 0 : 1;
    const tb = new Date(b.at).toDateString() === today ? 0 : 1;
    return ta - tb || new Date(a.at) - new Date(b.at);
  });
  const rows = sorted.map(e => {
    const d = new Date(e.at);
    const sameDay = d.toDateString() === today;
    const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
    const when = sameDay ? `今天 ${hm}` : `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
    const cycle = CYCLE[e.recur] || "";
    // 标题与周期标签贴在一起: 标签浮在行中间会看着跟谁都不挨着
    return `<div class="hrow ev" data-jump="today" title="到工作台的今日面板看">
      ${ic("clock", "sm")}
      <span class="rt-wrap"><span class="rt">${esc(e.title)}</span>
        ${cycle ? `<span class="tag">${cycle}</span>` : ""}</span>
      <span class="when mono">${esc(when)}</span>
    </div>`;
  });
  /* 今天的与往后的分开: 一个写着「今天的安排」的标题底下混着 11/28 的事,
     等于标题在说谎。往后那几件另起一个小标题「接下来」。 */
  const todayRows = rows.filter((_, i) => new Date(sorted[i].at).toDateString() === today);
  const laterRows = rows.filter((_, i) => new Date(sorted[i].at).toDateString() !== today);
  const head = (title, sub) => `<div class="hblk-h"><h2>${title}</h2>
      ${sub ? `<span class="sub">${sub}</span>` : ""}</div>`;
  el.innerHTML = head("今天的安排", `${todayRows.length} 件事`)
    + `<div class="hrows">${todayRows.join("")}</div>`
    + (laterRows.length ? head("接下来", `${laterRows.length} 件事`).replace("hblk-h", "hblk-h sub-h")
      + `<div class="hrows">${laterRows.join("")}</div>` : "");
}

/* 未处理素材: 手机分享来的截图/链接还没消化掉的。放在右栏最下面,
   它是"要处理的事", 不是"替你记着的事" —— 但只要有就该被看见。 */
function renderInbox(d) {
  const el = $("#h-inbox");
  if (!el) return false;
  const items = d.inbox || [];
  if (!items.length) { el.innerHTML = ""; el.hidden = true; return false; }
  el.hidden = false;
  el.innerHTML = `<div class="hblk-h"><h2>还没处理</h2>
      <span class="sub">${d.inbox_count ?? items.length} 份素材</span></div>
    <div class="mats">${items.slice(0, 2).map(m =>
      `<div class="mat" data-jump="inbox" title="到投递箱里处理">
        <span class="mt">${esc(m.content)}</span>
      </div>`).join("")}</div>
    <div class="hrest">${items.length > 2 ? `另外 ${items.length - 2} 份，` : ""}
      <button class="hint" data-go="inbox">去投递箱</button></div>`;
  return true;
}

function setCompanion(d) {
  const c = $("#companion");
  if (!c) return;
  const nudge = d.nudge, old = (d.longago || [])[0];
  c.querySelector(".say").textContent = nudge
    ? `「${nudge.title}」已经延后 ${nudge.snooze_count || 0} 次了。要不要拆成两半？`
    : old ? `有件事你可能想看看 —— ${old.content}` : "今天没什么要提醒您的。";
  c.classList.toggle("has-msg", !!(nudge || old));
}

const WEEK = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

/* 案头时钟: 首页是"今天"这一页, 页头原先没有任何时间坐标。
   自己按分界线排下一次刷新, 不用 60s 的 setInterval —— 后者会随标签页节流越漂越远。 */
function paintClock() {
  const el = $("#h-date");
  if (!el) return;
  const d = new Date();
  el.dateTime = new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  el.textContent = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`
    + ` · ${WEEK[d.getDay()]}`;
  el.hidden = false;
  setTimeout(paintClock, (59 - d.getSeconds()) * 1000 + 1000 - d.getMilliseconds());
}

/* 完成/切 Tab 都会触发刷新; /today 慢的时候旧响应后到会把新状态盖回去 */
let homeSeq = 0;

export async function refreshHome() {
  const seq = ++homeSeq;
  const el = $("#view-home");
  if (!el || el.hidden) return;
  const matter = $("#h-matter");
  showSkeleton(matter, 3, "tight");   // 首页是冷启动第一眼, 值得先占好台面
  try {
    const d = await (await api("/today")).json();
    if (seq !== homeSeq) return;
    $("#h-hello").textContent = greeting();
    renderPlan(d.plan);
    renderMatter(d.today_tasks || []);
    renderEvents(d.events || []);
    // 右栏三块都空的时候整栏收掉: 与其摆三个"还没有", 不如让台面占满
    const hasAside = [renderRemember(d.longago || []), renderThink(d.intentions || []),
      renderStalled(d.nudge), renderInbox(d)].some(Boolean);
    $(".desk").classList.toggle("no-aside", !hasAside);
    setCompanion(d);
  } catch (e) {
    if (seq !== homeSeq) return;
    showLoadError(matter, e);
    // 右栏三块是各自渲染的, 请求挂了它们会留在原地当空壳(还带着虚线分隔线) —— 一起收掉
    $(".desk")?.classList.add("no-aside");
    console.error(e);
  }
}

/* 首页里所有跳转: 进工作台并切到对应 Tab */
function goTab(name) {
  /* 先点 Tab 再切视图: activateTab 会把 workWarmed 置真, 后面 setView 就不会再补一次
     默认激活 —— 否则顺序反过来会先渲染一帧"今日"、白白发一次 /today, 再跳到目标 Tab。 */
  document.querySelector(`.tab[data-tab="${name}"]`)?.click();
  window.dispatchEvent(new CustomEvent("echo:view", { detail: "work" }));
  // setView("work") 会顺手摘掉 show-panel(≤960px 下面板是滑出层), 不补回来就是"点了没反应"
  document.body.classList.add("show-panel");
}

async function shelveIntent(btn) {
  const { id, intent } = btn.dataset;
  btn.disabled = true;
  try {
    const r = await (await api(`/memories/${id}/${intent}`, { method: "POST" })).json();
    toast(intent === "revive" ? "好，我继续帮你盯着"
      : r.shelved ? "已收进「已放下」" : "先降一档，再放下一次就不再提了", "ok");
    refreshHome();
  } catch (e) { toast(e.message, "no"); btn.disabled = false; }
}

async function completeTask(btn) {
  const row = btn.closest(".hrow");
  btn.disabled = true;
  row?.classList.add("done");   // 先给反馈再等接口: 勾了没反应, 人会再点一次
  try {
    await api(`/tasks/${btn.dataset.done}`, { method: "PATCH", body: JSON.stringify({ status: "done" }) });
    toast("记下了", "ok");
    // 划线淡出走完再重排, 否则点一下条目凭空消失, 像是页面坏了
    setTimeout(refreshHome, 420);
  } catch (e) { toast(e.message, "no"); btn.disabled = false; row?.classList.remove("done"); }
}

function bind() {
  const input = $("#h-input");
  // Capture 框也要自增高: 固定两行时贴一段长文只能在框里滚, 看不见自己写了什么
  input.addEventListener("input", () => { autoGrow(input); syncSendButtons(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); }
  });
  $("#h-send").onclick = submit;
  $("#h-attach").onclick = () => $("#h-file").click();
  document.querySelectorAll(".cap-hints .hint").forEach(b => {
    b.onclick = () => { input.value = b.dataset.q; input.focus(); syncSendButtons(); };
  });
  // 区块内容是异步渲染的, 用事件委托统一接, 不逐个重绑
  $("#view-home").addEventListener("click", (e) => {
    const intent = e.target.closest("[data-intent]");
    if (intent) return shelveIntent(intent);
    const done = e.target.closest("[data-done]");
    if (done) return completeTask(done);
    const go = e.target.closest("[data-go]");
    if (go) return goTab(go.dataset.go);
    const jump = e.target.closest("[data-jump]");
    if (jump) return goTab(jump.dataset.jump);
    if (e.target.closest(".hrow[data-task]")) goTab("tasks");
  });
  // 拖截图进首页: 和工作台同一条附件链路, 悬停同样给出可松手提示
  const flow = $(".home-flow");
  let dragDepth = 0;
  flow.addEventListener("dragenter", () => { dragDepth++; flow.classList.add("dragover"); });
  flow.addEventListener("dragover", (e) => e.preventDefault());
  flow.addEventListener("dragleave", () => {
    if (--dragDepth <= 0) { dragDepth = 0; flow.classList.remove("dragover"); }
  });
  flow.addEventListener("drop", (e) => {
    e.preventDefault();   // 同工作台: 拖非文件内容时不让浏览器导航走
    dragDepth = 0; flow.classList.remove("dragover");
    const files = [...(e.dataTransfer?.files || [])];
    if (!files.length) return;
    for (const f of files) addAttachmentFile(f, "拖入");
    renderAttachRow();
  });
}

/* 发送复用工作台的链路(SSE / 附件上传 / 会话创建), 首页不另写一套 */
function submit() {
  const box = $("#h-input");
  const text = box.value.trim();
  if (!text && !state.attachments.length) return;
  box.value = "";
  syncSendButtons();   // 文字已搬走: 首页发送键落回置灰
  window.dispatchEvent(new CustomEvent("echo:view", { detail: "work" }));
  const input = $("#input");
  input.value = text;
  syncSendButtons();   // 直接赋值不走 input 事件, 工作台发送键要跟着亮
  // 首页那颗按钮不会变成"停止", 所以在生成中直接调 sendMessage() 等于悄悄掐断回复。
  // 文案已经填进输入框, 说清楚为什么没有立刻发, 让用户到工作台自己按发送。
  if (state.sending) {
    input.focus();
    toast("Echo 正在写上一条回复; 文字已放进输入框, 到工作台按发送即可");
    return;
  }
  sendMessage();
}

export function initHome() {
  if (!$("#h-file")) {
    const f = document.createElement("input");
    f.type = "file"; f.multiple = true; f.id = "h-file"; f.hidden = true;
    document.body.appendChild(f);
    f.onchange = (e) => {
      for (const file of e.target.files) addAttachmentFile(file, "附件");
      e.target.value = "";
      renderAttachRow();
    };
  }
  bind();
  paintClock();
}
