/* 会话列表与切换. */
import { api } from "../api.js";
import { $, confirmBox, dayBucket, esc, fmtRel, promptBox, showLoadError, showSkeleton, toast } from "../dom.js";
import { ic } from "../icons.js";
import { t } from "../i18n.js";
import { state } from "../store.js";
import { decorateMemBadges } from "./membadges.js";
import { messagesHtml, renderMessages, scrollBottom, setScrollTop, stopInflight } from "./chat.js";
import { clearPendingSelection, refreshModelTrigger } from "./model-picker.js";

export async function loadSessions() {
  const seq = ++listSeq;   // 多个触发源(boot/发消息完/推送/删除)并发, 只认最新一号
  const el = $("#session-list");
  showSkeleton(el, 6, "tight");
  try {
    const list = await (await api("/sessions")).json();
    if (seq !== listSeq) return;
    state.sessions = list;
    renderSessions();
  } catch (e) { if (seq === listSeq) showLoadError(el, e); console.error(e); }
}

let listSeq = 0;
let query = "";   // 列表头的搜索过滤(标题包含, 不分大小写); 只作用于渲染, 不动 state.sessions

const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");

/* 标题跑马灯(同 ZCode TaskTitleOverflowText): 被截断的标题悬停 1 秒后向左匀速滚动, 滚完一份归零 ——
   两份标题首尾相接(间隔 24px), 所以看不出接缝; 40px/秒, 单趟不少于 6 秒, 每趟之间停 2 秒。
   系统开了"减少动态效果"就不滚(那时行上带原生 tooltip 兜底)。 */
const MQ_DELAY = 1000, MQ_SPEED = 40, MQ_MIN_RUN = 6000, MQ_REST = 2000, MQ_GAP = 24;
const marquee = new WeakMap();   // 行 → { timer, anim }: 行重绘后节点作废, 记录随之回收

function startMarquee(item) {
  stopMarquee(item);
  const title = item.querySelector(".t-title"), first = item.querySelector(".t-copy");
  if (!title || !first || reducedMotion.matches) return;
  if (first.offsetWidth <= title.clientWidth + 1) return;   // 没被截断就不滚
  const st = {};
  marquee.set(item, st);
  st.timer = setTimeout(() => {
    // 等待的这 1 秒里行可能已被重绘: 节点作废就收手, 别让定时器链吊着一个死节点
    if (!item.isConnected || marquee.get(item) !== st) return;
    const dist = first.offsetWidth + MQ_GAP;
    const run = Math.max(MQ_MIN_RUN, (dist / MQ_SPEED) * 1000);
    const step = () => {
      if (!item.isConnected || marquee.get(item) !== st) return;
      st.anim = item.querySelector(".t-in").animate(
        [{ transform: "translateX(0)" }, { transform: `translateX(-${dist}px)` }],
        { duration: run, easing: "linear", fill: "forwards" });
      st.anim.onfinish = () => { st.timer = setTimeout(step, MQ_REST); };
    };
    item.classList.add("marquee");
    step();
  }, MQ_DELAY);
}

function stopMarquee(item) {
  const st = marquee.get(item);
  if (!st) return;
  clearTimeout(st.timer);
  st.anim?.cancel();
  marquee.delete(item);
  item.classList.remove("marquee");
}

function renderSessions() {
  const el = $("#session-list");
  const q = query.trim().toLowerCase();
  const list = q ? state.sessions.filter(s => (s.title || "").toLowerCase().includes(q)) : state.sessions;
  // 后端按 updated_at 倒序返回, 所以同一个时间桶的会话必然连成一片 —— 只在组的第一条前插分组标题
  // (桶按新旧单调: 今天/昨天/N天前/本周/上周/本月/上月/更早, 同 ZCode timelineDateHeadings)
  let bucket = "";
  const rows = list.map(s => {
    const g = dayBucket(s.updated_at);
    // 换了分组: 先关掉上一段的 section, 再开新的(第一组只开不关)
    const head = g === bucket ? "" : `${bucket ? "</section>" : ""}<section class="sb-group"><h3 class="s-group">${g}</h3>`;
    bucket = g;
    // 行规格照 ZCode TaskListItem: 16px 状态槽(正在回复=转圈, 其余留空只为对齐) + 标题 + 右侧尾槽(时间与删除钮叠在同一格)
    const busy = state.sending && s.id === state.sessionId;
    const name = esc(s.title);
    // 原生 tooltip 会盖住跑马灯, 照 ZCode 不给; 开了"减少动态效果"时标题不滚, 才用它兜底
    const tip = reducedMotion.matches ? ` title="${name}"` : "";
    return `${head}<div class="sb-row"><div class="session-item ${s.id === state.sessionId ? "active" : ""}" data-id="${s.id}"${tip} tabindex="0" role="button"
         aria-label="${name}">
       <span class="sb-slot">${busy ? `<i class="sb-spin" title="${esc(t("sessions.replying"))}"></i>` : ""}</span>
       <span class="t-title"><span class="t-in"><span class="t-copy">${name}</span><span class="t-copy" aria-hidden="true">${name}</span></span></span>
       <span class="sb-tail">
         <span class="t-time">${fmtRel(s.updated_at)}</span>
         <button class="t-del" title="${esc(t("sessions.deleteSession"))}" aria-label="${esc(t("sessions.deleteSession"))}">${ic("x", "sm")}</button>
       </span>
     </div></div>`;
  }).join("") + (list.length ? "</section>" : "");   // 收尾: 关掉最后一个分组的 section
  const html = !list.length
    ? `<div class="sb-empty">${q ? esc(t("sessions.noMatch", { q: query.trim() })) : esc(t("sessions.emptyHint"))}</div>`
    : `<div class="sb-groups">${rows}</div>`;
  // 同一份数据不重绘: 一轮对话的每条消息都会触发一次会话变更广播, 全量重绘
  // 会打断悬停态(删除按钮闪没)和点按中的手势, 内容没变就一个节点都不动
  if (el.dataset.sig === html) return;
  el.dataset.sig = html;
  closeMenu();   // 菜单对着的那一行马上要被换掉
  el.innerHTML = html;
  el.querySelectorAll(".session-item").forEach(item => {
    item.onclick = (e) => {
      if (e.target.closest(".t-del")) return;
      switchSession(item.dataset.id);
    };
    item.querySelector(".t-del").onclick = (e) => { e.stopPropagation(); delSession(item); };
    item.ondblclick = (e) => { if (!e.target.closest(".t-del")) renameSession(item); };
    item.oncontextmenu = (e) => { e.preventDefault(); openMenu(item, e.clientX, e.clientY); };
    item.onmouseenter = () => startMarquee(item);
    item.onmouseleave = () => stopMarquee(item);
    // 键盘可达(同 ZCode 行为): Tab 聚焦, Enter/空格打开; 只认行自身的按键, 行内删除钮的回车不归这里
    item.onkeydown = (e) => {
      if (e.target !== item || (e.key !== "Enter" && e.key !== " ")) return;
      e.preventDefault();   // 空格不滚动列表
      switchSession(item.dataset.id);
    };
  });
  updateFade();
}

/* 删除这一行的会话(行上的删除钮与右键菜单共用) */
async function delSession(item) {
  const name = item.querySelector(".t-copy").textContent;
  if (!(await confirmBox({
    title: t("sessions.deleteConfirmTitle", { name }),
    body: t("sessions.deleteConfirmBody"),
    ok: t("sessions.delete"), danger: true,
  }))) return;
  try {
    await api(`/sessions/${item.dataset.id}`, { method: "DELETE" });
    toast(t("sessions.deleted"), "ok");
    if (state.sessionId === item.dataset.id) {
      // 删除的是当前会话: 必须先停在飞的生成/拉取, 否则 SSE 的 session 事件
      // 会把刚删掉的会话 id 复活进全局状态(界面看着是"新对话", 状态里是幽灵会话)
      switchSeq++;
      stopInflight();
      state.sessionId = null;
      $("#chat-title").textContent = t("nav.newChat");
      $("#chat-sub").textContent = "";
      renderMessages([]);
    }
    loadSessions();
  } catch (err) { toast(`✗ ${t("sessions.deleteFailed")}: ${err.message}`, "no"); }
}

/* 重命名(同 ZCode: 双击行, 或右键菜单)。后端只改标题、不动 updated_at —— 改个名字不该把会话顶到最前 */
async function renameSession(item) {
  const cur = state.sessions.find(s => s.id === item.dataset.id);
  const name = await promptBox({ title: t("sessions.renameTitle"), value: cur ? cur.title : "" });
  if (!name || (cur && name === cur.title)) return;
  try {
    await api(`/sessions/${item.dataset.id}`, { method: "PATCH", body: JSON.stringify({ title: name }) });
    toast(t("sessions.renamed"), "ok");
    if (state.sessionId === item.dataset.id) $("#chat-title").textContent = name;
    loadSessions();
  } catch (err) { toast(`✗ ${t("sessions.renameFailed")}: ${err.message}`, "no"); }
}

/* 行的右键菜单(同 ZCode 会话行): 重命名 / 删除。
   以前右键直接弹删除确认 —— 手一滑就进了一次删除流程。 */
let menuEl = null, menuRow = null;   // menuRow: 菜单正对着的那一行
const menuOutside = (e) => { if (!menuEl.contains(e.target)) closeMenu(); };
const menuKey = (e) => {
  if (e.key !== "Escape") return;
  e.preventDefault();
  const row = menuRow;
  closeMenu();
  row?.focus();
};

function closeMenu() {
  if (!menuEl || menuEl.hidden) return;
  menuEl.hidden = true;
  menuRow = null;
  document.removeEventListener("pointerdown", menuOutside, true);
  document.removeEventListener("keydown", menuKey, true);
  window.removeEventListener("resize", closeMenu);
  document.removeEventListener("scroll", closeMenu, true);
}

function openMenu(item, x, y) {
  if (!menuEl) {
    document.body.insertAdjacentHTML("beforeend", `<div id="session-menu" role="menu" aria-label="${esc(t("sessions.actions"))}" hidden>
        <button role="menuitem" data-act="rename">${esc(t("sessions.rename"))}</button>
        <button role="menuitem" data-act="delete" class="danger">${esc(t("sessions.delete"))}</button>
      </div>`);
    menuEl = $("#session-menu");
    menuEl.onclick = (e) => {
      const act = e.target.closest("[data-act]")?.dataset.act, row = menuRow;
      closeMenu();
      if (act === "rename" && row) renameSession(row);
      else if (act === "delete" && row) delSession(row);
    };
  }
  menuRow = item;
  menuEl.hidden = false;
  // 靠边时往回收: 整张菜单都得留在窗口里
  menuEl.style.left = `${Math.max(4, Math.min(x, innerWidth - menuEl.offsetWidth - 4))}px`;
  menuEl.style.top = `${Math.max(4, Math.min(y, innerHeight - menuEl.offsetHeight - 4))}px`;
  menuEl.querySelector("button").focus({ preventScroll: true });
  // 菜单之外按下 / 滚动 / 窗口变化都收起
  document.addEventListener("pointerdown", menuOutside, true);
  document.addEventListener("keydown", menuKey, true);
  window.addEventListener("resize", closeMenu);
  document.addEventListener("scroll", closeMenu, true);
}

/* 滚动区边缘渐隐(同 ZCode ScrollFadeViewport): 上下各 24px, 哪一侧还有被卷走的内容就淡哪一侧 */
function updateFade() {
  const el = $("#session-list");
  if (!el) return;
  const max = el.scrollHeight - el.clientHeight;
  let fade = "none";
  if (max > 1) {
    const top = el.scrollTop > 1, bottom = el.scrollTop < max - 1;
    fade = top && bottom ? "both" : top ? "top" : bottom ? "bottom" : "none";
  }
  if (el.dataset.fade !== fade) el.dataset.fade = fade;
}

/* 侧栏的一次性接线: 快捷键提示文案 / 列表头搜索 / 滚动渐隐. 由 main.js 的 bind() 调用 */
export function initSessionList() {
  const el = $("#session-list"), wrap = $("#session-search-wrap");
  const input = $("#session-search"), btn = $("#btn-session-search");
  // 与 main.js 的 Ctrl/Cmd+N 一致: Mac 显示符号键帽, 其余平台写 Ctrl
  $(".sb-kbd").textContent = /Mac|iPhone|iPad/.test(navigator.platform || "") ? "⌘ N" : "Ctrl N";

  const open = (on) => {
    wrap.hidden = !on;
    btn.setAttribute("aria-expanded", String(on));
    if (on) input.focus();
    else if (query) { query = ""; input.value = ""; renderSessions(); }   // 关掉搜索 = 清掉过滤
  };
  btn.onclick = () => open(wrap.hidden);
  input.addEventListener("input", () => { query = input.value; renderSessions(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); open(false); btn.focus(); }
    else if (e.key === "Enter") {   // 回车直接打开第一条匹配
      const first = el.querySelector(".session-item");
      if (first && query.trim()) switchSession(first.dataset.id);
    }
  });

  let raf = 0;
  const schedule = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; updateFade(); }); };
  el.addEventListener("scroll", schedule, { passive: true });
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(schedule).observe(el);
  window.addEventListener("resize", schedule);
}

/* 快速连点两个会话时, 先发的请求可能后回来 —— 不加序号就会把上一个会话的消息
   画进当前视图(标题是 B, 内容是 A)。和 chat.js 的 streamSeq 同一套路。 */
let switchSeq = 0;

/* ---------- 历史分页(T43): 首屏只取最近一页, 更早的按页往回翻 ----------
   以前是一次拉 500 条全量渲染: 会话越长首屏越卡, 超过 500 条的更早历史还会
   在 API 层被静默截断(再也看不到, 用户毫不知情)。游标 = (created_at, id)
   二元组 —— 后端时间戳只精确到秒, 同秒消息靠 id 决胜, 单用时间会漏/重。 */
const PAGE = 60;
let firstLoaded = null;      // 已渲染的最旧一条(下一页的游标锚点)
let noMore = false;          // 已翻到会话开头
let loadingEarlier = false;  // 防连点: 一页没回来之前不再发

function paintSub(count) {
  $("#chat-sub").textContent = count
    ? (noMore ? t("sessions.messageCount", { n: count }) : t("sessions.loadedCount", { n: count }))
    : "";
}

/* 副标题计数会随流式/本地追加漂移: 发送完一轮(+1 问 +1 答)后按 DOM 实况重算,
   否则"43 条消息"在聊完两句之后还挂着旧的。由 chat.js 的收尾调用。 */
export function refreshSubCount() {
  paintSub($("#messages").querySelectorAll(".msg").length);
}

function mountLoadEarlier() {
  $("#load-earlier")?.remove();
  if (noMore || !firstLoaded) return;
  $("#messages").insertAdjacentHTML("afterbegin",
    `<div id="load-earlier"><button class="btn ghost small">${esc(t("sessions.loadEarlier"))}</button></div>`);
  $("#load-earlier button").onclick = () => loadEarlier();
}

async function loadEarlier() {
  if (loadingEarlier || noMore || !firstLoaded) return;
  const seq = switchSeq;
  const btn = $("#load-earlier button");
  loadingEarlier = true;
  btn.disabled = true;
  btn.textContent = t("sessions.loading");
  let older;
  try {
    older = await (await api(`/sessions/${state.sessionId}/messages?limit=${PAGE}` +
      `&before_at=${encodeURIComponent(firstLoaded.created_at)}&before_id=${firstLoaded.id}`)).json();
  } catch (e) {
    loadingEarlier = false;
    if (seq === switchSeq) {
      if (btn.isConnected) { btn.disabled = false; btn.textContent = t("sessions.loadEarlier"); }
      toast(`${t("sessions.loadEarlierFailed")}: ${e.message}`, "no");
    }
    return;
  }
  loadingEarlier = false;
  if (seq !== switchSeq) return;   // 已经切到别的会话了, 这份迟到的结果丢掉
  const el = $("#messages");
  const oldH = el.scrollHeight, oldTop = el.scrollTop;
  if (older.length) {
    // 旧首条的节点要在插入前抓住: 插入后它前面多了 older.length 条, 按下标找会找错人
    const anchorEl = el.querySelector(".msg");
    const gapMs = new Date(firstLoaded.created_at) - new Date(older[older.length - 1].created_at);
    firstLoaded = older[0];
    el.insertAdjacentHTML("afterbegin", messagesHtml(older));
    // 边界补章: 旧首条的 stamp 是按"当时是首屏第一条"给定的(必带), 拼上来后
    // 它前面有了真邻居 —— 与新页尾条不足 10 分钟就该摘掉, 规则才和 messagesHtml 一致
    const prev = anchorEl?.previousElementSibling;
    if (gapMs < 10 * 60000 && prev?.classList.contains("stamp")) prev.remove();
    decorateMemBadges(el);   // 更早的消息里也可能带 [m:xxxx] 引用标记
  }
  noMore = older.length < PAGE;
  mountLoadEarlier();   // 重建按钮(noMore 时自动消失), 仍在最顶
  // 锚住视线: 追的是头顶内容, 落点不能动(瞬时到位, 不走 #messages 的平滑滚动)
  setScrollTop(el, el.scrollHeight - oldH + oldTop);
  scrollBottom();       // 只刷新"回底部"按钮可见性; 用户在半空不会真被拽到底
  paintSub(el.querySelectorAll(".msg").length);
}

export async function newChat() {
  switchSeq++;         // 作废在飞的会话拉取, 否则迟到的消息会盖掉这个空白新对话
  stopInflight();   // 生成中开新对话: 先停掉在飞的流, 否则它会把 sessionId 改回旧会话
  state.sessionId = null;
  $("#chat-title").textContent = t("nav.newChat");
  $("#chat-sub").textContent = "";
  renderMessages([]);
  clearPendingSelection();   // 新对话从全局默认开始, 不继承上一个对话的选择
  renderSessions();   // 立刻摘掉旧会话的高亮: 不然界面同时是「新对话」+ 亮着的旧会话
  document.body.classList.remove("show-sessions");  // 手机端选完自动收起浮层(T9)
  $("#input").focus();
}

export async function switchSession(id) {
  const seq = ++switchSeq;
  if (id !== state.sessionId) stopInflight();   // 切走即在飞的回复不再往当前视图里画
  state.sessionId = id;
  // 标题/选中态立刻落定: 点谁就该马上看到谁, 不等网络
  const sess = state.sessions.find(s => s.id === id);
  $("#chat-title").textContent = sess ? sess.title : "";
  refreshModelTrigger();   // 会话级的模型/档位要跟着切: 不然显示的还是上一个对话的
  document.querySelectorAll(".session-item").forEach(x =>
    x.classList.toggle("active", x.dataset.id === id));
  document.body.classList.remove("show-sessions");  // 手机端选完自动收起浮层(T9)
  firstLoaded = null;
  noMore = false;
  loadingEarlier = false;
  let msgs;
  try {
    msgs = await (await api(`/sessions/${id}/messages?limit=${PAGE}`)).json();
  } catch (e) {
    if (seq === switchSeq) toast(`${t("sessions.openFailed")}: ${e.message}`, "no");
    return;
  }
  if (seq !== switchSeq) return;   // 已经切到别的会话了, 这份迟到的结果丢掉
  firstLoaded = msgs[0] || null;
  noMore = msgs.length < PAGE;
  renderMessages(msgs);
  mountLoadEarlier();
  paintSub(msgs.length);
}
