/* 对话区的模型选择器(参考 ZCode 的模型面板): 一个按钮 + 一个浮层.
   左列供应商分组、右列模型与思考强度; 选择只作用于当前会话(空会话则带到首条消息),
   不写回全局配置 —— 换模型不该把所有历史会话一起改掉。
   浮层骨架照 sessions.js 的 #session-menu(position:fixed + 外部点击/Esc/滚动/改窗口收起). */
import { api } from "../api.js";
import { $, esc, toast } from "../dom.js";
import { t } from "../i18n.js";
import { state } from "../store.js";
import {
  PROVIDER_CATALOG, keyRequired, findPreset, logoHtml,
} from "../providers.js";

/* 思考档位的显示名. 值本身是发给端点的(空 = 不发/端点默认), 不能翻译 */
const LEVEL_LABEL = {
  "": "chat.thinkDefault",
  minimal: "chat.thinkMinimal",
  low: "chat.thinkLow",
  medium: "chat.thinkMedium",
  high: "chat.thinkHigh",
  max: "chat.thinkMax",
};

/* 后端没给 levels 时的兜底(老版本后端/自定义端点). 按主机名判:
   GLM 只认 low/high/max, 其余(方舟/OpenAI 系)多一个 medium —— 给 GLM 送 medium
   不会报错, 而是静默退回"不发档位", 看起来就像设置没生效. */
const DEFAULT_LEVELS = ["", "low", "medium", "high", "max"];
const GLM_LEVELS = ["", "low", "high", "max"];
const isGlm = base => /(^|\.)(open\.bigmodel\.cn|api\.z\.ai)$/i.test(
  (() => { try { return new URL(base).hostname; } catch { return ""; } })());

let S = null;          // GET /api/llm/settings 的快照(供应商/模型清单 + 全局默认)
let picker = null;     // 浮层元素
let triggerBtn = null; // 触发器按钮(#btn-model)

/* 只列"能直接用"的供应商: 有模型、并且要么有密钥要么是本地端点 */
function usableProviders(settings) {
  const out = [];
  for (const p of settings.providers) {
    const preset = findPreset(p.id);
    const base = p.base_url || preset?.base || "";
    const models = p.models?.length ? p.models : (preset?.models || []);
    if (!base || !models.length) continue;
    if (keyRequired(base) && !p.api_key_set) continue;
    out.push({
      id: p.id,
      name: p.name || preset?.name || p.id,
      base,
      models,
      preset,
      levels: p.levels || (isGlm(base) ? GLM_LEVELS : DEFAULT_LEVELS),
    });
  }
  return out;
}

const settings = async () => {
  if (!S) S = await (await api("/llm/settings")).json();
  return S;
};

/* 当前会话(或全局默认)的选择: provider/model/thinking 三项, 空 = 继承.

   有 sessionId 时只认会话记录 —— pick* 只服务于"还没落库的新对话",
   若在这里也用 || 兜到 pick*, 会话显式选了"默认档"(空串)会被上一个
   对话的暂存值顶掉. */
export function currentSelection() {
  const sess = state.sessions.find(s => s.id === state.sessionId);
  if (sess) {
    return { provider: sess.provider || "", model: sess.model || "",
             thinking: sess.thinking || "" };
  }
  return {
    provider: state.pickProvider || "",
    model: state.pickModel || "",
    thinking: state.pickThinking || "",
  };
}

/* 触发器上显示的文字: 模型名(拿不到就退回全局默认) */
function triggerLabel() {
  const sel = currentSelection();
  if (sel.model) return sel.model;
  return S?.active?.model || t("chat.pickModel");
}

export function paintTrigger() {
  if (!triggerBtn) return;
  const m = triggerLabel();
  triggerBtn.querySelector(".mname").textContent = m;
  const label = t("chat.modelPickerTitle", { m });
  triggerBtn.title = label;
  triggerBtn.setAttribute("aria-label", label);   // title 不进无障碍名, 屏读器读不到
}

/* 把一次选择写进"当前会话"; 还没会话就暂存, 首条消息带走 */
async function commit(sel) {
  if (state.sessionId) {
    try {
      await api(`/sessions/${state.sessionId}`, {
        method: "PATCH", body: JSON.stringify(sel),
      });
      const sess = state.sessions.find(s => s.id === state.sessionId);
      if (sess) Object.assign(sess, sel);
    } catch (e) {
      toast(`✗ ${e.message || e}`, "no");
      return false;
    }
  } else {
    state.pickProvider = sel.provider || "";
    state.pickModel = sel.model || "";
    state.pickThinking = sel.thinking || "";
  }
  paintTrigger();
  return true;
}

const outside = (e) => { if (picker && !picker.contains(e.target) && !triggerBtn.contains(e.target)) closePicker(); };
const onKey = (e) => {
  if (e.key !== "Escape") return;
  e.preventDefault();
  closePicker();
  triggerBtn?.focus({ preventScroll: true });
};
/* 页面滚动时浮层会跟触发器脱节: 关掉. 但浮层自己的列表要能滚 ——
   在浮层内部滚动不该触发关闭(否则模型一多就滚不动了). */
const onScroll = (e) => {
  if (picker && e.target instanceof Node && picker.contains(e.target)) return;
  closePicker();
};

export function closePicker() {
  if (!picker || picker.hidden) return;
  picker.hidden = true;
  document.removeEventListener("pointerdown", outside, true);
  document.removeEventListener("keydown", onKey, true);
  window.removeEventListener("resize", closePicker);
  document.removeEventListener("scroll", onScroll, true);
}

function rowHtml(p, m, sel) {
  const on = p.id === sel.provider && m === sel.model;
  return `<button type="button" class="mpp-item${on ? " on" : ""}" data-pid="${esc(p.id)}" data-model="${esc(m)}"
      role="menuitemradio" aria-checked="${on}">
      <span class="mono">${esc(m)}</span>
      ${on ? '<svg class="ic sm" aria-hidden="true"><use href="#i-check"/></svg>' : ""}
    </button>`;
}

function renderPicker() {
  if (!S) return;
  const sel = currentSelection();
  // 还没选过: 视觉上高亮全局默认那家/那个模型(用户点它 = 固化成本会话选择)
  const curPid = sel.provider || S.active.provider || "";
  const curModel = sel.model || S.active.model || "";
  const provs = usableProviders(S);
  const groups = provs.map(p => {
    const head = `<div class="mpp-group">${logoHtml(p.preset || { icon: "plus" })}<span>${esc(p.name)}</span></div>`;
    const rows = p.models.map(m => rowHtml(p, m, { provider: curPid, model: curModel })).join("");
    return `<section class="mpp-sec">${head}${rows}</section>`;
  }).join("") || `<p class="mpp-empty">${t("chat.noUsableModel")}</p>`;

  // 档位跟随当前选中的那家: GLM 只认 low/high/max, 其余多一个 medium
  const curProf = provs.find(p => p.id === curPid);
  const levels = curProf?.levels || DEFAULT_LEVELS;
  const curLevel = sel.thinking || "";
  const pins = levels.map(lv => `
      <button type="button" class="mpp-lv${curLevel === lv ? " on" : ""}"
        data-level="${esc(lv)}"
      >${esc(t(LEVEL_LABEL[lv] || lv))}</button>`).join("");

  picker.innerHTML = `
    <div class="mpp-head">${esc(t("chat.modelPickerHead"))}</div>
    <div class="mpp-body">${groups}</div>
    <div class="mpp-foot">
      <span class="mpp-foot-label">${esc(t("chat.thinkingStrength"))}</span>
      <span class="seg mpp-levels">${pins}</span>
    </div>`;
}

/* 渲染后必须重新绑: innerHTML 会换掉所有节点, 上一轮挂的 onclick 全丢 */
function redraw() {
  renderPicker();
  bindPicker();
}

function bindPicker() {
  picker.querySelectorAll(".mpp-item").forEach(b => {
    b.onclick = async () => {
      const ok = await commit({ provider: b.dataset.pid, model: b.dataset.model });
      if (ok) { redraw(); paintTrigger(); }
    };
  });
  picker.querySelectorAll(".mpp-lv").forEach(b => {
    b.onclick = async () => {
      const ok = await commit({ provider: currentSelection().provider || S.active.provider || "",
                                model: currentSelection().model || S.active.model || "",
                                thinking: b.dataset.level });
      if (ok) { redraw(); paintTrigger(); }
    };
  });
}

export async function openPicker() {
  if (!picker) return;
  try { S = await settings(); } catch (e) { toast(`✗ ${e.message || e}`, "no"); return; }
  redraw();          // 渲染 + 绑事件(两步必须一起做, 见 redraw)
  picker.hidden = false;
  // 贴着整个输入框的上沿弹出(不是贴着工具栏): 工具栏在输入框下方, 从那儿往上弹
  // 会盖住正在编辑的文字. 左缘与模型按钮对齐, 再夹进视口.
  const r = triggerBtn.getBoundingClientRect();
  const box = document.querySelector(".composer-row")?.getBoundingClientRect() || r;
  picker.style.left = `${Math.max(4, Math.min(r.left, innerWidth - picker.offsetWidth - 4))}px`;
  const top = box.top - picker.offsetHeight - 8;
  picker.style.top = `${Math.max(4, top < 4 ? box.bottom + 8 : top)}px`;
  picker.querySelector(".mpp-item.on, .mpp-item")?.focus({ preventScroll: true });
  document.addEventListener("pointerdown", outside, true);
  document.addEventListener("keydown", onKey, true);
  window.addEventListener("resize", closePicker);
  document.addEventListener("scroll", onScroll, true);
}

/* 聊天页挂载时调一次: 造浮层、绑触发器、显示当前选择 */
export async function mountModelPicker() {
  triggerBtn = $("#btn-model");
  if (!triggerBtn) return;
  S = null;
  document.body.insertAdjacentHTML("beforeend", `
    <div id="model-picker" class="mpp" role="menu" aria-label="${esc(t("chat.modelPickerAria"))}" hidden></div>`);
  picker = $("#model-picker");
  triggerBtn.onclick = () => (picker.hidden ? openPicker() : closePicker());
  triggerBtn.setAttribute("aria-expanded", "false");
  try {
    await settings();
  } catch { /* 拿不到设置就显示通用文案, 点开时会再试一次 */ }
  paintTrigger();
}

/* 切会话后调用: 会话自己的选择变了, 触发器文案要跟着变 */
export function refreshModelTrigger() {
  if (triggerBtn) paintTrigger();
}

/* 会话被删/新建: 清掉"暂存待落库"的选择 */
export function clearPendingSelection() {
  state.pickProvider = "";
  state.pickModel = "";
  state.pickThinking = "";
  paintTrigger();
}

export const modelPickerReady = () => loaded;
