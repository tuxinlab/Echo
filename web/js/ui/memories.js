/* 记忆面板: 列表/搜索/审计操作(T30) + 「已放下」意图组(T34).
   默认只列现行有效记忆; 开"含历史"显示已被取代的旧记忆(灰显+生效区间);
   开"已放下"只列被搁置的意图(不主动回访, 可一键复活).
   卡片标签用语义说法(你确认过/存疑/我猜的), 不暴露内部数字. */
import { api } from "../api.js";
import { $, confirmBox, esc, promptBox, showLoadError, showSkeleton, toast } from "../dom.js";
import { ic } from "../icons.js";
import { switchSession } from "./sessions.js";

let showExpired = false;
let showShelved = false;

function fmtDay(iso) {
  return iso ? iso.slice(0, 10) : "";
}

/* 相对时间: 审计卡上的"最近被想起" —— 人对"3 天前"的敏感度远高于具体日期 */
function relDay(iso) {
  if (!iso) return "";
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86400000);
  if (days <= 0) return "今天";
  if (days === 1) return "昨天";
  if (days < 30) return `${days} 天前`;
  const months = Math.round(days / 30);
  return months < 12 ? `${months} 个月前` : `${Math.round(days / 365)} 年前`;
}

/* 信任标签: 只说人话, 不堆符号 —— 颜色已经由 .ok/.warn 承担语义 */
function trustChip(m) {
  if (m.status === "shelved") return `<span class="chip warn" title="Echo 不再主动提起">已放下${m.shelve_count > 0 ? ` · ${m.shelve_count} 次` : ""}</span>`;
  if (m.status === "confirmed" || m.last_confirmed_at) return `<span class="chip ok">你确认过</span>`;
  if (m.status === "unsure") return `<span class="chip warn">存疑</span>`;
  if (m.status === "corrected") return `<span class="chip">修正过</span>`;
  if (m.mention_count > 1) return `<span class="chip">你说起过 ${m.mention_count} 次</span>`;
  if ((m.confidence ?? 1) < 0.6) return `<span class="chip warn">我猜的</span>`;
  return "";
}

/* 记忆类型: 后端枚举是 fact/profile/episode/intention。直接印出来就是内部字段名,
   和本文件"标签说人话"的原则相冲突(情绪标记也犯过同样的毛病)。 */
const KIND_LABEL = { fact: "事实", profile: "画像", episode: "片段", intention: "意向" };

function card(m) {
  const expired = !!m.valid_until;
  const shelved = m.status === "shelved";
  const chips = [
    `<span class="kind">${esc(KIND_LABEL[m.kind] || m.kind)}</span>`,
    expired ? `<span class="chip warn mono" title="已被新记忆取代, 仅留档">${fmtDay(m.valid_from)} ~ ${fmtDay(m.valid_until)}</span>`
            : (m.valid_from ? `<span class="chip mono" title="生效起点">自 ${fmtDay(m.valid_from)}</span>` : ""),
    trustChip(m),
    m.recall_count > 0 ? `<span class="chip mono" title="Echo 在对话里用过这条记忆的次数与最近一次">被想起 ${m.recall_count} 次${m.last_recalled_at ? ` · ${relDay(m.last_recalled_at)}` : ""}</span>` : "",
  ].join("");
  const ops = expired ? `
    <button class="op del" data-act="del" data-id="${m.id}" title="彻底删除">${ic("x", "sm")}</button>`
    : shelved ? `
    <button class="op ok" data-act="revive" data-id="${m.id}" title="仍想做: 复活并重新进入点名">${ic("play", "sm")}<span>复活</span></button>
    <button class="op del" data-act="del" data-id="${m.id}" title="忘记">${ic("x", "sm")}</button>`
    : `
    <button class="op ok" data-act="confirm" data-id="${m.id}" title="确认属实">${ic("check", "sm")}</button>
    <button class="op" data-act="edit" data-id="${m.id}" title="修改内容">${ic("pen", "sm")}</button>
    <button class="op" data-act="unsure" data-id="${m.id}" title="存疑(降权保留)">${ic("question", "sm")}</button>
    ${m.kind === "intention" ? `<button class="op" data-act="shelve" data-id="${m.id}" title="放下: 降一档, 连续两次不再提">${ic("sleep", "sm")}</button>` : ""}
    <button class="op" data-act="chain" data-id="${m.id}" title="版本时间线(我是不是一直想做这个)">${ic("history", "sm")}</button>
    <button class="op" data-act="source" data-id="${m.id}" title="跳回来源对话">${ic("link", "sm")}</button>
    <button class="op del" data-act="del" data-id="${m.id}" title="忘记">${ic("x", "sm")}</button>`;
  return `<div class="memory-card${expired ? " expired" : ""}${shelved ? " shelved" : ""}">
    <div class="ops">${ops}</div>
    <div class="chips">${chips}</div>
    <div class="content long toggle" style="--clamp:4" title="点开展看全文">${esc(m.content)}</div>
  </div>`;
}

/* 搜索框已经防抖 300ms, 但防抖挡不住"乱序返回": 慢的旧查询后回来会把新结果盖掉。
   所以每次请求发一个号, 只有最新那一号才允许写 DOM。 */
let memSeq = 0;

export async function refreshMemories(q = "") {
  const seq = ++memSeq;
  const el = $("#memory-list");
  showSkeleton(el, 4);
  try {
    const flag = showExpired ? "&include_expired=true" : "";
    const shelveFlag = showShelved ? "&status=shelved" : "";
    const list = await (await api(`/memories?limit=60&q=${encodeURIComponent(q)}${flag}${shelveFlag}`)).json();
    if (seq !== memSeq) return;
    if (!list.length) {
      el.innerHTML = `<div class="empty">${q ? "没有匹配的记忆"
        : (showShelved ? "没有已放下的意图"
          : (showExpired ? "没有记忆" : "还没有记忆<br>多和 Echo 聊聊"))}</div>`;
      return;
    }
    el.innerHTML = list.map(card).join("");
    el.querySelectorAll(".op").forEach(b => { b.onclick = () => act(b, q); });
  } catch (e) { if (seq === memSeq) showLoadError(el, e); console.error(e); }
}

async function act(b, q) {
  const id = b.dataset.id, actName = b.dataset.act;
  try {
    if (actName === "confirm") {
      await api(`/memories/${id}/confirm`, { method: "POST" });
      toast("已确认属实", "ok");
      refreshMemories(q);
    } else if (actName === "unsure") {
      await api(`/memories/${id}/unsure`, { method: "POST" });
      toast("已标记存疑, 会降权但不删除", "ok");
      refreshMemories(q);
    } else if (actName === "shelve") {
      const r = await (await api(`/memories/${id}/shelve`, { method: "POST" })).json();
      toast(r.shelved ? "已收进「已放下」" : "先降一档, 再放下一次就不再提了", "ok");
      refreshMemories(q);
    } else if (actName === "revive") {
      await api(`/memories/${id}/revive`, { method: "POST" });
      toast("好, Echo 继续帮你盯着", "ok");
      refreshMemories(q);
    } else if (actName === "edit") {
      const cur = b.closest(".memory-card")?.querySelector(".content")?.textContent || "";
      const next = await promptBox({ title: "修改这条记忆", body: "改完 Echo 以后就按新的说法记。", value: cur });
      if (next === null || !next.trim()) return;
      await api(`/memories/${id}`, { method: "PATCH", body: JSON.stringify({ content: next.trim() }) });
      toast("已修改", "ok");
      refreshMemories(q);
    } else if (actName === "chain") {
      const cardEl = b.closest(".memory-card");
      const open = cardEl.querySelector(".chain");
      if (open) { open.remove(); return; }  // 再点一次收起
      b.disabled = true;  // 请求在飞时再点会查不到 .chain 而叠出第二个时间线(且永远收不掉)
      try {
        const r = await (await api(`/memories/${id}/chain`)).json();
        if (!r.ok) { toast(r.error || "拉取失败", "no"); return; }
        if (r.chain.length <= 1) { toast("这条记忆还没有历史版本", "ok"); return; }
        const div = document.createElement("div");
        div.className = "chain";
        div.innerHTML = r.chain.map((c, i) => `
          <div class="chain-item${c.valid_until ? " expired" : ""}">
            <span class="chain-tag">${i === r.chain.length - 1 ? "└现行" : `v${i + 1}`}</span>
            <span class="chain-range">${fmtDay(c.valid_from)}${c.valid_until ? `~${fmtDay(c.valid_until)}` : " 至今"}</span>
            <span class="chain-text">${esc(c.content)}</span>
          </div>`).join("");
        cardEl.appendChild(div);
      } finally { b.disabled = false; }
    } else if (actName === "source") {
      const src = await (await api(`/memories/${id}/source`)).json();
      if (!src.ok) { toast(src.error || "没有来源", "no"); return; }
      await switchSession(src.session_id);
      // 没有 "chat" 这个 tab(对话是中间栏): 窄屏下把滑出面板收起来, 才看得见刚打开的会话
      document.body.classList.remove("show-panel");
    } else if (actName === "del") {
      const expired = !!b.closest(".memory-card")?.classList.contains("expired");
      if (!(await confirmBox({
        title: expired ? "彻底删除这条历史记忆？" : "让 Echo 忘记这条记忆？",
        body: expired ? "留档的旧版本一并清掉，找不回来。" : "删掉之后它不会再被想起，也找不回来。",
        ok: "删除", danger: true,
      }))) return;
      await api(`/memories/${id}`, { method: "DELETE" });
      toast("已删除", "ok");
      refreshMemories(q);
    }
  } catch (err) { toast(`✗ ${err.message}`, "no"); }
}

export function bindMemoryPanel() {
  const bar = document.querySelector("#tab-memories .panel-toolbar");
  if (bar && !bar.querySelector("#memory-expired")) {
    const mk = (id, text) => {
      const label = document.createElement("label");
      label.className = "tiny muted";
      label.style.cssText = "white-space:nowrap;display:flex;align-items:center;gap:4px;cursor:pointer";
      label.innerHTML = `<input type="checkbox" id="${id}">${text}`;
      bar.appendChild(label);
      return label.querySelector("input");
    };
    mk("memory-expired", "含历史").onchange = (e) => {
      showExpired = e.target.checked;
      if (showExpired) {
        // 与"已放下"对称互斥: 后端 status 过滤套在 include_expired 之后, 两个都勾时"含历史"完全失效
        showShelved = false;
        const shv = bar.querySelector("#memory-shelved");
        if (shv) shv.checked = false;
      }
      refreshMemories($("#memory-search")?.value || "");
    };
    mk("memory-shelved", "已放下").onchange = (e) => {
      showShelved = e.target.checked;
      if (showShelved) {  // 两组互斥: 看搁置时不必叠历史
        showExpired = false;
        const his = bar.querySelector("#memory-expired");
        if (his) his.checked = false;
      }
      refreshMemories($("#memory-search")?.value || "");
    };
  }
}
