/* 今日面板(T29+T35): 六段式一屏——今天/近期日程/最近在想/未处理素材/很久以前想做/连延点名. */
import { api } from "../api.js";
import { $, esc, isOverdue, showLoadError, showSkeleton, toast } from "../dom.js";
import { ic } from "../icons.js";
import { refreshTasks } from "./tasks.js";

/* 多个触发源(切 Tab/完成待办/意图按钮)都会并发调 refreshToday, 慢的旧响应
   后到会把刚刷新的数据盖回去 —— 只有最新一号请求允许落地(同 taskSeq 套路)。 */
let todaySeq = 0;

function fmtDue(iso) {
  if (!iso) return "无时间";
  const d = new Date(iso), now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  if (d < now) return `逾期${sameDay ? "" : ` ${d.getMonth() + 1}/${d.getDate()}`}`;
  return sameDay ? `今天 ${hm}` : `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
}

function intentButtons(m) {
  // T34 意图生命周期: 仍想做=复活(算一次确认); 放下=降一档, 连续两次自动收进"已放下"
  return `<span class="ops">
    <button class="btn ghost tiny" data-intent="revive" data-id="${m.id}" title="排回视野, Echo 会继续帮你盯着">${ic("check", "sm")}<span>仍想做</span></button>
    <button class="btn ghost tiny" data-intent="shelve" data-id="${m.id}" title="降一档; 连续放下两次就不再提了">${ic("sleep", "sm")}<span>放下</span></button></span>`;
}

/* quiet: 空着不占位。今日面板是干活的手边, 不是自我介绍页 ——
   "以后会出现在这里"这类占位说一次就够(Today 首页已经讲过), 六段里挂三条空话
   只会让面板看起来像没填完的表单。有实际指引意义的空态(今天/日程/素材)保留。 */
function section(icon, title, items, empty, cls = "", jump = "", quiet = false) {
  const attr = jump ? ` data-jump="${jump}"` : "";
  const head = `<b>${ic(icon, "sm")}<span>${title}</span></b>`;
  if (!items || !items.length) {
    if (quiet) return "";
    return `<div class="today-sec ${cls}"${attr}>${head}<div class="empty">${empty}</div></div>`;
  }
  return `<div class="today-sec ${cls}"${attr}>${head}${items.join("")}</div>`;
}

export async function refreshToday() {
  const seq = ++todaySeq;
  const el = $("#today-list");
  showSkeleton(el, 6);   // 今日页是默认首屏: 不铺骨架的话冷启动是一片无声空白
  try {
    const d = await (await api("/today")).json();
    if (seq !== todaySeq) return;
    /* 逾期降噪: 列表按到期时间排, 第一条逾期项就是拖得最久的那条 —— 只让它飘红,
       其余退成灰字(与待办面板、Today 首页同一套规则)。 */
    let hotTaken = false;
    const todayItems = d.today_tasks.map(t => {
      const over = isOverdue(t.due_at);
      const hot = over && !hotTaken ? (hotTaken = true, true) : false;
      return `<div class="today-item" data-id="${t.id}">
        <span class="title">${esc(t.title)}</span><span class="due mono ${hot ? "over" : (over ? "stale" : "")}">${fmtDue(t.due_at)}</span>
      </div>`;
    });
    /* 行里还有按钮/次要信息时, 标题独占一行(has-ops/wrap-meta):
       320px 的面板里, 标题与按钮抢同一条基线 → 标题只剩 47px, 每行三个字,
       一条要点被撑成 230px 高的窄条, 根本没法读。 */
    const wantItems = (d.intentions || []).map(m =>
      `<div class="today-item has-ops"><span class="title">${esc(m.content)}</span><span class="meta muted tiny">提过 ${m.mention_count} 次</span>
        ${intentButtons(m)}</div>`);
    // 素材正文可能很长: 夹到两行, 点开整行去投递箱看全文
    const inboxItems = (d.inbox || []).map(m =>
      `<div class="today-item stack"><span class="title long" style="--clamp:2">${esc(m.content)}</span></div>`);
    const longagoItems = (d.longago || []).map(m =>
      `<div class="today-item has-ops"><span class="title">${esc(m.content)}</span><span class="meta muted tiny mono">${(m.updated_at || "").slice(0, 10)}</span>
        ${intentButtons(m)}</div>`);
    const nudge = d.nudge
      ? `<div class="today-item nudge has-ops"><span class="title">${esc(d.nudge.title)}</span>
           <span class="meta due over mono">已延后 ${d.nudge.snooze_count} 次</span>
           <span class="ops"><button class="btn ghost tiny" data-nudge-done="${d.nudge.id}">先放下</button></span></div>`
      : [];
    // T2: 当天 AI 日计划置顶在"我想提醒你"段(planner 落盘, 隔日自然过期)
    let planItems = [];
    if (d.plan && ((d.plan.top || []).length || d.plan.note)) {
      const topTxt = (d.plan.top || []).join(" → ");
      planItems = [`<div class="today-item wrap-meta"><span class="title">${ic("target", "sm")} ${esc(topTxt || d.plan.note)}</span>
        <span class="meta muted tiny">${esc(topTxt ? `${d.plan.note} · ${d.plan.generated_at || ""}生成` : `AI 计划 · ${d.plan.generated_at || ""}生成`)}</span></div>`];
    }
    const eventItems = (d.events || []).map(e => {
      const dt = new Date(e.at), now = new Date();
      const sameDay = dt.toDateString() === now.toDateString();
      const hm = `${String(dt.getHours()).padStart(2, "0")}:${String(dt.getMinutes()).padStart(2, "0")}`;
      const when = sameDay ? `今天 ${hm}` : `${dt.getMonth() + 1}/${dt.getDate()} ${dt.getHours() || dt.getMinutes() ? hm : ""}`.trim();
      const cycle = { weekly: "每周", monthly: "每月", yearly: "每年" }[e.recur] || "";
      return `<div class="today-item"><span class="title">${esc(e.title)}</span><span class="muted tiny mono">${cycle}${when}</span></div>`;
    });
    el.innerHTML =
      section("flame", "今天", todayItems, "今天没有安排。和 Echo 说「帮我记一下…」", "", "tasks") +
      section("cal", "近期日程", eventItems, "最近 7 天没有日程。和 Echo 说「9月10日要汇报」就能记上") +
      section("spark", "你最近一直在想", wantItems, "反复提起的意向会出现在这里", "", "memories", true) +
      section("inbox", `未处理素材 (${d.inbox_count ?? 0})`, inboxItems, "随手发来的截图/链接会沉淀在这里", "", "inbox") +
      section("history", "很久以前你想做", longagoItems, "还没有被遗忘的旧想法", "", "memories", true) +
      section("robot", "我想提醒你", [...planItems, ...nudge], "没有拖延过多的事情, 干得漂亮", "nudge-sec", "tasks");
    // 连延点名: 一键完成
    el.querySelectorAll("[data-nudge-done]").forEach(b => {
      b.onclick = async () => {
        b.disabled = true;
        try {
          await api(`/tasks/${b.dataset.nudgeDone}`, { method: "PATCH", body: JSON.stringify({ status: "done" }) });
        } catch (err) {
          b.disabled = false;
          toast(`没有记上: ${err.message}`, "no");
          return;
        }
        refreshToday(); refreshTasks();
      };
    });
    // 意图生命周期(T34): 仍想做/放下
    el.querySelectorAll("[data-intent]").forEach(b => {
      b.onclick = async () => {
        b.disabled = true;
        try {
          const r = await (await api(`/memories/${b.dataset.id}/${b.dataset.intent}`, { method: "POST" })).json();
          if (b.dataset.intent === "revive") toast("好, Echo 继续帮你盯着", "ok");
          else toast(r.shelved ? "已收进「已放下」, 想做随时捡回来" : "先降一档, 再放下一次就不再提了", "ok");
        } catch (err) { toast(err.message, "no"); }
        refreshToday();
      };
    });
    // 段落快捷跳转(T29 收尾): 整段事项可点 → 对应 Tab; 段内按钮(仍想做/放下/先放下)不触发
    el.querySelectorAll(".today-sec[data-jump] .today-item").forEach(it => {
      it.onclick = (e) => {
        if (e.target.closest("button")) return;
        const tab = it.closest(".today-sec").dataset.jump;
        document.querySelector(`.tab[data-tab="${tab}"]`)?.click();
      };
    });
  } catch (e) {
    if (seq === todaySeq) showLoadError(el, e);   // 后端不通时给文案和重试指引, 不留死白屏
    console.error(e);
  }
}
