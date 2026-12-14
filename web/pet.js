/* Echo 桌宠逻辑: 形象动画+拖拽(记忆位置) + 待办折叠头悬停显隐 + WS 气泡(免打扰) + 快速记待办 + 唤起主窗.
   与主界面共用后端地址(localStorage 同源共享).
   形象三路线(T51): parametric=参数猫(canvas 程序化, 默认, AI 可捏) / builtin=内置素材精灵表 /
   custom=自制视频精灵表 —— 后两条走同一套 sprite 引擎, 参数猫走 param-pet.js 渲染器. */
import { PARAM_ACTIONS, ParamPet, normalizeDesign } from "./param-pet.js";
import { collectZones, zonesChanged } from "./pet-zones.js";
import { initI18n, onLangChange, t } from "./js/i18n.js";
import "./js/i18n-locales.js";   // 副作用: 注册语言表(T53; 桌宠是独立文档, 自己接一份)
// ES module 自带严格模式(原 "use strict" 由 module 语义承担)

const $ = (s) => document.querySelector(s);
const state = {
  backend: localStorage.getItem("echo_backend") || "",
  token: localStorage.getItem("echo_token") || "",
  ws: null,
  wsBackoff: 2000,
  dnd: { start: "", end: "" },  // 免打扰时段
  dragging: false,               // 手动拖拽中(暂停跟随/漫步)
  follow: false,                 // 跟随鼠标(仅桌面端)
  followTimer: null,
  strolling: false,              // 悠闲漫步进行中
  wanderTimer: null,
  zoom: 1,                       // T52: 桌宠整体缩放(persona.pet_scale), 页面逻辑坐标全部乘它
  privacy: false,                // T49: 用户正在输密码(壳广播 pet-privacy)→ 🙈 且不动
  fullscreen: false,             // T49: 全屏忙(壳广播 pet-fullscreen)→ 气泡静默
  qaOpen: false,                 // 快速记待办表单正开着(点外关闭的判据)
  agentPhase: null,              // T49: Echo 干活相位 thinking/tool/idle(WS agent_status)
  agentTimer: null,
  builtins: [],                  // 内置宠物列表(web/pets/index.json)
  sprite: {                      // 精灵表动画引擎(hatch-pet 路线)
    on: false, meta: null, url: "",
    action: null, frame: 0, timer: null, onceEnd: null,
    sig: "", facing: 1, scale: 1,
  },
  param: {                       // 参数猫引擎(T51): canvas 程序化渲染
    on: false, pet: null, sig: "",
  },
};
const inTauri = () => !!(window.__TAURI_INTERNALS__ || window.__TAURI__);
const tauriWin = () => window.__TAURI__?.window?.getCurrentWindow?.();
const apiUrl = (p) => `${state.backend}/api${p}`;
/* 附件地址要带令牌: <img src> / background-image 发不出 Authorization 头,
   只能走 require_auth 支持的 ?token= 通道 —— 漏了它, 配了令牌的后端会让宠物直接隐形
   (startSpriteMode 会先把静态形象藏起来等精灵表)。 */
const fileUrl = (id) => {
  const base = apiUrl(`/files/${id}`);
  return state.token ? `${base}?token=${encodeURIComponent(state.token)}` : base;
};
function headers(json = true) {
  const h = {};
  if (json) h["Content-Type"] = "application/json";
  if (state.token) h["Authorization"] = `Bearer ${state.token}`;
  return h;
}
function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

/* ---------- 后端地址: 主窗口已配置则共享; 否则用内联输入配置 ---------- */
function askBackend() {
  showBubble(`首次使用, 请填后端地址:<br>
    <input id="bb-in" style="width:100%;margin-top:4px" placeholder="http://127.0.0.1:8317">
    <button id="bb-go" class="bb-btn">连接</button>`, 120000);
  $("#bb-go").onclick = () => {
    const url = $("#bb-in").value.trim().replace(/\/+$/, "");
    if (!url) return;
    state.backend = url;
    localStorage.setItem("echo_backend", url);
    start();  // 重新初始化
    showBubble(t("pet.connected"), 3000);   // 顺手换掉那个挂了 2 分钟的表单气泡
  };
}
async function loadPetConfig() {
  try {
    const r = await fetch(apiUrl("/config"), { headers: headers(false) });
    if (!r.ok) return;
    const cfg = await r.json();
    // 静态形象: 配置了用附件, 否则明确回退默认
    $("#pet-avatar").src = cfg.persona?.avatar_id
      ? fileUrl(cfg.persona.avatar_id)
      : "assets/pet-default.png";
    state.dnd = {
      start: (cfg.persona?.dnd_start || "").trim(),
      end: (cfg.persona?.dnd_end || "").trim(),
    };
    // T52 桌宠缩放: CSS zoom 整页缩放 + Rust 命令联动窗口尺寸与穿透分区.
    // 变化才应用(60s 轮询不该反复 resize 窗口); 老后端无此键时保持 1.0
    const zoom = Math.min(Math.max(Number(cfg.persona?.pet_scale) || 1, 0.5), 2);
    if (Math.abs(state.zoom - zoom) > 0.001) {
      state.zoom = zoom;
      document.documentElement.style.zoom = zoom;
      pushZones();           // zoom 变则所有 rect 全变, 立即重测下发
      if (inTauri()) {
        try { window.__TAURI_INTERNALS__.invoke("set_pet_scale", { scale: zoom }); } catch {}
      }
    }
    // 三种宠物模式(T51): parametric=参数猫(默认) / builtin=内置素材 / custom=用户素材(精灵表→静态回退)
    const mode = cfg.persona?.pet_mode || "parametric";
    let handled = false;
    if (mode === "parametric") {
      handled = useParametric(cfg.persona?.pet_design || "");
    } else if (mode === "builtin") {
      handled = await useBuiltin(cfg.persona?.pet_builtin || "");
    } else if (cfg.persona?.pet_sheet_id && cfg.persona?.pet_meta) {
      const sig = `${cfg.persona.pet_sheet_id}|${cfg.persona.pet_meta}`;
      if (!(state.sprite.on && state.sprite.sig === sig)) {  // 无变化不重启动画
        try {
          const meta = JSON.parse(cfg.persona.pet_meta);
          await preloadSheet(fileUrl(cfg.persona.pet_sheet_id));
          state.sprite.sig = sig;
          startSpriteMode(fileUrl(cfg.persona.pet_sheet_id), meta);
        } catch (e) {
          console.warn("精灵表载入失败, 回退静态形象(下轮轮询会重试)", e);
          state.sprite.sig = "";   // 清掉 sig: 不然轮询的守卫会一直跳过, 宠物从此隐形
          stopSpriteMode();
        }
      }
      handled = true;
    }
    if (!handled) stopSpriteMode();  // 无动画素材 → 静态形象(浮动+摇摆)
  } catch {}
}

/* 精灵表要先确认真能加载再切换: 直接设 backgroundImage 的话, 图 404/令牌失效时
   动画层在、内容是空的, 而静态形象已经藏了 —— 宠物隐形且不自愈。 */
function preloadSheet(url) {
  return new Promise((resolve, reject) => {
    const probe = new Image();
    probe.onload = () => resolve(url);
    probe.onerror = () => reject(new Error(`精灵表加载失败: ${url}`));
    probe.src = url;
  });
}

/* ---------- 参数猫(T51): 参数解析失败回退静态, 永远有猫可看 ---------- */
function useParametric(designText) {
  let design = null;
  try {
    design = normalizeDesign(JSON.parse(designText || "{}"));
  } catch { /* JSON 坏了走 null → 回退静态形象, 下轮轮询等修好的配置 */ }
  if (!design) { stopParamMode(); return false; }
  const sig = "param:" + JSON.stringify(design);
  if (state.param.on && state.param.sig === sig) return true;  // 无变化不重启
  stopSpriteMode();
  if (!state.param.pet) state.param.pet = new ParamPet($("#pet-canvas"));
  state.param.pet.set(design);
  state.param.pet.start();
  $("#pet-canvas").hidden = false;
  $("#pet-avatar").style.visibility = "hidden";
  $("#pet-touch").classList.add("sheet-mode");   // 停用静态浮动, 参数猫自带呼吸
  state.param.sig = sig;
  state.param.on = true;
  playAction("idle");
  return true;
}
function stopParamMode() {
  if (!state.param.on) return;
  state.param.on = false;
  state.param.sig = "";
  state.param.pet?.stop();
  $("#pet-canvas").hidden = true;
  $("#pet-avatar").style.visibility = "";
  $("#pet-touch").classList.remove("sheet-mode");
}
/* 当前动作名(参数猫与精灵表两个引擎各记各的, 路由层统一取) */
function currentAction() {
  return state.param.on ? state.param.pet?.action : state.sprite.action?.name;
}
/* 形象动画是否在跑(参数猫或精灵表) —— 跟随/漫步的朝向与动作切换两套引擎都要生效 */
const animOn = () => state.sprite.on || state.param.on;

/* ---------- 精灵表引擎: 状态机 idle/walk/run/click/drag, 按行按帧切换 ---------- */
const hasAction = (n) => state.param.on
  ? PARAM_ACTIONS.includes(n)                                   // 参数猫全动作原生支持
  : (state.sprite.on && state.sprite.meta.actions.some(a => a.name === n));

function applyFacing() {  // 朝向翻转(移动方向) + 缩放适配触控区(128px), 原点底部中心
  if (state.param.on) { state.param.pet?.setFacing(state.sprite.facing); return; }
  const s = state.sprite;
  $("#pet-sprite").style.transform = `scaleX(${s.facing}) scale(${s.scale})`;
}
function startSpriteMode(sheetUrl, meta) {
  // w 和 h 都要校验: 只查 w 的话, 缺 h 会让 scale 变成 NaN(transform 整条被浏览器丢掉),
  // 同时 height 写成 "NaNpx" 被忽略 → 精灵塌成 0 高, 而静态形象已经藏起来了 = 宠物直接隐形。
  const w = Number(meta?.frame?.w), h = Number(meta?.frame?.h);
  if (!(w > 0) || !(h > 0) || !meta?.actions?.length) return;
  stopParamMode();   // 两路引擎互斥(T51): 切到素材表先收掉参数猫
  state.sprite = { ...state.sprite, on: true, meta, url: sheetUrl, facing: 1,
    scale: Math.min(128 / w, 128 / h, 1) };
  const el = $("#pet-sprite");
  el.hidden = false;
  $("#pet-avatar").style.visibility = "hidden";
  $("#pet-touch").classList.add("sheet-mode");  // 停用静态浮动, 动画自带动作
  el.style.width = `${w}px`;
  el.style.height = `${h}px`;
  el.style.backgroundImage = `url("${sheetUrl}")`;
  // CSS absolute: 底边贴地、由 marginLeft 水平居中, 缩放原点底部中心
  el.style.marginLeft = `${-w / 2}px`;
  el.style.transformOrigin = "bottom center";
  applyFacing();
  playAction("idle");
}
function stopSpriteMode() {  // 回退静态形象(浮动+摇摆)
  if (!state.sprite.on) return;
  state.sprite.on = false;
  clearInterval(state.sprite.timer);
  $("#pet-sprite").hidden = true;
  $("#pet-avatar").style.visibility = "";
  $("#pet-touch").classList.remove("sheet-mode");
}

/* ---------- 内置宠物(web/pets/ 相对路径, 同一套素材服务浏览器与桌面端) ---------- */
async function loadBuiltins() {
  if (state.builtins.length) return state.builtins;
  try {
    const r = await fetch("pets/index.json");
    if (r.ok) state.builtins = await r.json();
  } catch {}
  return state.builtins;
}
async function useBuiltin(id) {
  const list = await loadBuiltins();
  const pet = list.find(p => p.id === id) || list[0];
  if (!pet) return false;
  const sig = `builtin:${pet.id}`;
  if (state.sprite.on && state.sprite.sig === sig) return true;  // 无变化不重启
  try {
    const meta = await (await fetch(`pets/${pet.id}/pet.json`)).json();
    await preloadSheet(`pets/${pet.id}/sheet.webp`);   // 载不进来就回退静态, 别隐形
    state.sprite.sig = sig;
    startSpriteMode(`pets/${pet.id}/sheet.webp`, meta);
    return true;
  } catch {
    state.sprite.sig = "";   // 失败清 sig, 下轮轮询还能重试
    return false;
  }
}
function drawSpriteFrame() {
  const s = state.sprite;
  const col = s.frame % s.action.frames;
  $("#pet-sprite").style.backgroundPosition =
    `-${col * s.meta.frame.w}px -${s.action.row * s.meta.frame.h}px`;
}
function playAction(name, { once = false, onEnd = null } = {}) {
  if (state.param.on) { state.param.pet?.setAction(name); return; }   // 参数猫: 引擎自管单次动作的回收
  const s = state.sprite;
  if (!s.on) return;
  let a = s.meta.actions.find(x => x.name === name);
  if (!a) a = s.meta.actions.find(x => x.name === "idle");  // 兜底回 idle
  if (!a) return;
  clearInterval(s.timer);
  s.action = a;
  s.frame = 0;
  s.onceEnd = once ? onEnd : null;
  drawSpriteFrame();
  const fps = a.fps || s.meta.fps || 8;
  s.timer = setInterval(() => {
    s.frame++;
    if (s.frame >= a.frames) {
      if (once) {
        clearInterval(s.timer);
        const cb = s.onceEnd;
        s.onceEnd = null;
        playAction("idle");
        if (cb) cb();
        return;
      }
      s.frame = 0;  // 循环
    }
    drawSpriteFrame();
  }, 1000 / fps);
}

/* ---------- 交互反应: 素材含对应动作行才播, 否则让位给默认行为 ---------- */
function spriteClickReact() {
  if (!hasAction("click")) return false;
  playAction("click", { once: true });
  return true;
}
function spriteDragReact(dragging) {
  if (!animOn()) return;
  playAction(dragging && hasAction("drag") ? "drag" : "idle");
}

/* ---------- 免打扰: 时段内气泡/摇摆静默, 消息仍入库 ---------- */
function inDND() {
  if (!state.dnd.start || !state.dnd.end) return false;
  const toMin = (s) => { const [h, m] = s.split(":").map(Number); return (h || 0) * 60 + (m || 0); };
  const now = new Date();
  const cur = now.getHours() * 60 + now.getMinutes();
  const a = toMin(state.dnd.start), b = toMin(state.dnd.end);
  return a <= b ? (cur >= a && cur < b) : (cur >= a || cur < b);
}

/* ---------- 待办卡内容轮询(显隐不在这里定, 交给下方悬停/瞬显汇合点) ---------- */
async function refreshTodos() {
  try {
    const r = await fetch(apiUrl("/tasks?status=open"), { headers: headers(false) });
    if (!r.ok) return;
    const tasks = await r.json();
    const card = $("#todo-card");
    todoHasItems = tasks.length > 0;
    if (todoHasItems) {
      applyTodoVisibility();  // 有待办也不主动显示: 可见性全权交给悬停/瞬显汇合点
    } else {
      card.classList.add("hidden");  // 没有待办: 悬停也无从显示, 照旧强制收起
      pushZones();
    }
    $("#todo-count").textContent = tasks.length ? t("common.items", { n: tasks.length }) : "";
    const now = Date.now();
    const visible = tasks.slice(0, 8);
    /* 与主站同一套逾期降噪: 只有拖得最久的那条飘红, 其余留灰 —— 三条全红等于没有重点 */
    const worst = visible.filter(t => t.due_at && new Date(t.due_at) < now)
      .sort((a, b) => new Date(a.due_at) - new Date(b.due_at))[0];
    $("#todo-items").innerHTML = visible.map(t => {
      const overdue = t.due_at && new Date(t.due_at) < now;
      const due = t.due_at
        ? `<span class="t-due">${overdue ? t("common.overduePlain") + " " : ""}${t.due_at.slice(5, 10).replace("-", "/")}</span>` : "";
      return `<li class="${overdue ? (worst && t.id === worst.id ? "overdue late" : "overdue") : ""}" data-id="${t.id}">
        <button class="t-done" title="完成">✓</button>
        <span>${escapeHtml(t.title)}</span>${due}</li>`;
    }).join("");
    $("#todo-items").querySelectorAll(".t-done").forEach(b => {
      b.onclick = async (e) => {
        e.stopPropagation();
        const li = b.closest("li");
        li.classList.add("done-now");
        // fetch 只在网络层失败才 reject, 401/404 会安静地 resolve —— 不查 ok 就是"划掉了但其实没完成"
        try {
          const r = await fetch(apiUrl(`/tasks/${li.dataset.id}`), {
            method: "PATCH", headers: headers(),
            body: JSON.stringify({ status: "done" }),
          });
          if (!r.ok) throw new Error(r.status === 401 ? t("pet.backendToken") : `HTTP ${r.status}`);
        } catch (err) {
          li.classList.remove("done-now");
          showBubble(t("pet.updateFailed", { msg: escapeHtml(err.message) }), 4000);
          return;
        }
        setTimeout(refreshTodos, 400);
      };
    });
  } catch {}
}

/* ---------- 待办卡显隐: 与 #pet-ops 同一套悬停节奏 —— 悬停形象/操作条才露面, 显现只给折叠头,
   点头部才展开明细, 全部离开 600ms 后一起收起 ---------- */
let todoHover = false;      // 光标正悬停在形象/操作条/待办卡(接线在 setupAvatarInteraction, 不再扫矩形)
let todoHasItems = false;   // 后端当前确有待办(任何显示的前提)
let todoFlashUntil = 0;     // 瞬显截止时间戳(quickAdd 成功后 5s)
let todoHideT = null;       // 离开后的 600ms 延迟收起
let todoFlashT = null;      // 瞬显到点的复查
/* 可见性汇合点: 悬停/瞬显/隐私/拖拽都只改这里的输入, class 由它统一落 ——
   两条路径各自抢 hidden 的话, 瞬显刚 remove 的会被悬停的延迟计时又 add 回去。
   显现只给折叠头: 「从 hidden 到可见」的这一刻补上 collapsed, 每次重新悬停/瞬显都
   从个数条开始; 卡已可见时不碰 collapsed, 用户点开的明细不会被轮询/瞬显打回去。 */
function applyTodoVisibility() {
  const card = $("#todo-card");
  const show = todoHasItems && !state.dragging && !state.privacy
    && (todoHover || Date.now() < todoFlashUntil);
  if (show) {
    if (card.classList.contains("hidden")) card.classList.add("collapsed");
    clearTimeout(todoHideT);
    card.classList.remove("hidden");
    pushZones();   // class 落地即下发分区(事件驱动), 300ms 轮询只做兜底校准
    return;
  }
  if (card.classList.contains("hidden")) return;  // 已收着: 别空转计时器
  clearTimeout(todoHideT);
  todoHideT = setTimeout(() => { card.classList.add("hidden"); pushZones(); }, 600);  // 同 #pet-ops 的 lateHide 参数
}
/* quickAdd 成功后的瞬显: 5s 后自动收; 显现的同样是折叠头(hidden→visible 转换在汇合点里折叠),
   期间用户悬停形象/操作条/卡则由悬停接管(以汇合点裁决为准) */
function flashTodoCard() {
  todoFlashUntil = Date.now() + 5000;
  clearTimeout(todoFlashT);
  todoFlashT = setTimeout(() => { todoFlashUntil = 0; applyTodoVisibility(); }, 5000);
  applyTodoVisibility();
}
/* ---------- 气泡 ---------- */
function showBubble(html, ms = 8000) {
  const b = $("#bubble");
  b.innerHTML = html;
  b.classList.remove("hidden");
  pushZones();               // 显形即下发(穿透分区含气泡)
  wiggle();
  clearTimeout(b._t);
  b._t = setTimeout(() => { b.classList.add("hidden"); pushZones(); }, ms);
}
function wiggle() {
  const a = $("#pet-touch");
  a.classList.remove("wiggle");
  void a.offsetWidth;
  a.classList.add("wiggle");
}

/* ---------- 快速记待办: 双击形象, 内联输入(仅待办, 不经 AI) ---------- */
/* 统一关闭出口: ✕/Esc/点外/失焦超时/回车成功全走这里。qaOpen 是「点外关闭」的判据 ——
   收表单不清旗标的话, 之后随便点一下窗口都会把下一条无关气泡误关掉。 */
function closeQaAdd() {
  if (!state.qaOpen) return;
  state.qaOpen = false;
  const b = $("#bubble");
  // 焦点还挂在表单里(典型是 #qa-in)就主动移走: 表单藏了焦点还在的话, 盲打回车会向
  // 看不见的表单静默提交待办
  const ae = document.activeElement;
  if (ae && (ae.id === "qa-in" || b.contains(ae))) ae.blur();
  clearTimeout(b._t);   // 失焦时挂的 10s 自动收一并清掉
  b.classList.add("hidden");
  pushZones();
}
function quickAdd() {
  showBubble(`<div class="qa-row"><span>${t("pet.quickAdd")}</span><button id="qa-close" title="关闭">×</button></div>
    <input id="qa-in" style="width:100%;margin-top:4px" placeholder="要做的事, 回车确认">
    <div class="bb-hint">${t("pet.quickAddHint")}</div>`, 60000);
  state.qaOpen = true;
  const b = $("#bubble"), input = $("#qa-in");
  const holdOpen = () => clearTimeout(b._t);  // 聚焦/打字期间挂起超时: 别把正在打的字连框藏掉
  $("#qa-close").onclick = closeQaAdd;
  input.addEventListener("focus", holdOpen);
  input.addEventListener("blur", () => {
    if (!state.qaOpen) return;
    clearTimeout(b._t);
    b._t = setTimeout(closeQaAdd, 10000);  // 失焦 10s 后自动收
  });
  input.addEventListener("keydown", async (e) => {
    holdOpen();
    if (e.isComposing) return;  // 中文输入法组字中按 Esc 是取消组字, 不该顺手关表单(回车同理)
    if (e.key === "Escape") { closeQaAdd(); return; }
    if (e.key !== "Enter" || !input.value.trim()) return;
    const v = input.value.trim();
    let title = v, due = null;
    const m = v.match(/^(.*?)\s*@\s*(\d{4}-\d{2}-\d{2})$/);
    if (m) { title = m[1]; due = m[2]; }
    try {
      const r = await fetch(apiUrl("/tasks"), {
        method: "POST", headers: headers(),
        body: JSON.stringify({ title, due_at: due }),
      });
      if (!r.ok) throw new Error(r.status === 401 ? "后端要访问令牌" : `HTTP ${r.status}`);
      closeQaAdd();
      showBubble(t("pet.saved"), 3000);
      refreshTodos();
      flashTodoCard();  // 成功后瞬显待办卡 5s(可见性仍由 applyTodoVisibility 统一裁决)
    } catch (err) {
      state.qaOpen = false;  // 表单已被错误气泡替换, 旗标别留成真的
      showBubble(t("pet.saveFailed", { msg: escapeHtml(err.message) }), 5000);
    }
  });
  input.focus();
  holdOpen();  // focus 没成(被系统抢走)时也别让 60s 兜底把空表单收成谜
}

/* ---------- WS 推送 ---------- */
/* 半开检测: 服务端每 30s 发一个 ping, 但笔记本睡眠/换网之后 readyState 仍停在 OPEN,
   两边都不报错 —— 只有"多久没听到任何动静"能发现。桌宠窗口经常一开好几天,
   又没有主界面那种"切回前台"的时机可以自查, 所以只能靠这个定时器。 */
const WS_HEARTBEAT_MS = 30000;
let wsLiveness = 0, wsRetry = 0;
function armWsLiveness(ws) {
  clearTimeout(wsLiveness);
  wsLiveness = setTimeout(() => {
    if (state.ws === ws && ws.readyState === 1) { try { ws.close(); } catch {} }
  }, WS_HEARTBEAT_MS * 2 + 5000);
}
function scheduleWsRetry() {
  clearTimeout(wsRetry);
  wsRetry = setTimeout(connectWS, state.wsBackoff);
  state.wsBackoff = Math.min(state.wsBackoff * 2, 30000);
}
function connectWS() {
  if (!state.backend) return;
  // 先摘掉旧 socket 的 onclose 再关: 否则 start() 被重复点一次就多一条链,
  // 两条链各自 onclose→重连, 越滚越多。
  if (state.ws) { try { state.ws.onclose = null; state.ws.close(); } catch {} }
  const wsUrlBase = state.backend.replace(/^http/, "ws");
  try {
    state.ws = new WebSocket(
      `${wsUrlBase}/ws${state.token ? `?token=${encodeURIComponent(state.token)}` : ""}`);
  } catch { scheduleWsRetry(); return; }
  const ws = state.ws;
  /* 握手也可能永远既不完成也不报错(代理吞掉 Upgrade), 10 秒没 open 就掐掉走重连。 */
  const connectTimer = setTimeout(() => {
    if (ws.readyState !== 1) { try { ws.close(); } catch {} }
  }, 10000);
  ws.onmessage = (m) => {
    if (state.ws === ws) armWsLiveness(ws);   // 任何服务端流量都算"还活着"
    if (m.data === "ping") { ws.send("pong"); return; }
    let ev; try { ev = JSON.parse(m.data); } catch { return; }
    if ((ev.type === "trigger" || ev.type === "task_due") && ev.content) {
      // 免打扰时段/输密码/全屏忙: 静默, 消息已在「Echo 提醒」会话里(推送层不受影响)
      if (inDND() || state.privacy || state.fullscreen) return;
      showBubble(`<b>${escapeHtml(ev.name === "task_due" ? "待办提醒" : (ev.name || "Echo"))}</b><br>${escapeHtml(String(ev.content).slice(0, 160))}`, 12000);
    } else if (ev.type === "config") {
      loadPetConfig();  // 主窗口改了配置 → 形象/免打扰热更新
    } else if (ev.type === "agent_status") {
      setAgentStatus(ev.phase, ev.name);  // T49: Echo 干活演出(推模型, 后端只在相位变化时发)
    }
  };
  ws.onopen = () => { state.wsBackoff = 2000; clearTimeout(connectTimer); armWsLiveness(ws); };  // 连上了就把退避归零, 否则网络抖过一次之后永远 30s 一续
  ws.onclose = () => {
    clearTimeout(connectTimer); clearTimeout(wsLiveness);
    if (state.ws === ws) state.ws = null;
    // 断线后后端推不了 idle: 停在 thinking/tool 的 chip 会永远挂着, 这里就地复位
    if (state.agentPhase && state.agentPhase !== "idle") setAgentStatus(null);
    scheduleWsRetry();
  };
}

/* ---------- T49 壳信号: 密码防偷窥 + 全屏勿扰(检测在 Rust 壳, 表现在本页) ---------- */
function setupShellSignals() {
  if (!inTauri()) return;
  try {
    window.__TAURI__?.event?.listen("pet-fullscreen", (e) => {
      state.fullscreen = !!e.payload;
    });
    window.__TAURI__?.event?.listen("pet-privacy", (e) => setPrivacy(!!e.payload));
  } catch {}
}
function setPrivacy(on) {
  if (state.privacy === on) return;
  state.privacy = on;
  $("#privacy-badge").classList.toggle("hidden", !on);
  if (on) {
    $("#bubble").classList.add("hidden");  // 不看也不打扰: 输密码途中弹气泡等于偷看
    pushZones();
    applyTodoVisibility();                 // 待办卡同理, 走汇合点延迟收(600ms)
  }
}

/* ---------- T49 AI 干活演出: Echo 思考/用工具时状态 chip + 小动作 ----------
   后端只在相位变化时推 agent_status; 素材含 typing 动作行就代打(T17 管线可加),
   没有就轻轻摇晃示意 —— 永远不注入真实按键, 纯视觉演出。 */
function setAgentStatus(phase, name) {
  const chip = $("#pet-status");
  if (!phase || phase === "idle") {
    if (state.agentPhase && state.agentPhase !== "idle") {
      chip.classList.add("hidden");
      clearInterval(state.agentTimer);
      state.agentTimer = null;
      if (animOn() && currentAction() === "typing") playAction("idle");
    }
    state.agentPhase = "idle";
    return;
  }
  state.agentPhase = phase;
  chip.textContent = phase === "tool" ? t("pet.usingTool", { name: name || t("pet.agentTool") }) : t("pet.thinking");
  chip.classList.remove("hidden");
  clearInterval(state.agentTimer);
  if (hasAction("typing")) {
    playAction("typing");
  } else {
    state.agentTimer = setInterval(() => {
      if (!state.privacy && !state.dragging) wiggle();  // 输密码/拖拽时不摇
    }, 1500);
  }
}

/* ---------- 点击穿透分区: 实测可见交互元素矩形, 经 set_pet_zones 下发 Rust ----------
   Rust hit_test 每 150ms 对照分区放行/穿透鼠标。分区不再写死: 待办卡折叠时只剩头部药丸、
   气泡没显示时完全不占拦截区 —— 空透明区照常穿透, 底下窗口点得到。
   hidden class 是显隐唯一裁判(opacity:0 的元素 rect 并不归零, 光看尺寸会误判);
   getBoundingClientRect 已含 CSS zoom(见 pet-zones.js 头注), 直接就是 Rust 侧窗口逻辑坐标。 */
const ZONE_ELS = ["#pet-touch", "#pet-ops", "#todo-card", "#bubble", "#pet-menu"];
let lastZones = [];   // 最近一次下发的分区; 右键菜单弹出位置也按它钳制
function measureZones() {
  const rects = ZONE_ELS.map((sel) => {
    const el = document.querySelector(sel);
    if (!el || el.classList.contains("hidden")) return null;
    const r = el.getBoundingClientRect();
    return { x: r.left, y: r.top, w: r.width, h: r.height };
  }).filter(Boolean);
  return collectZones(rects);
}
function pushZones() {
  const zones = measureZones();
  if (!zonesChanged(zones, lastZones)) return;   // 没变化不打扰 IPC
  lastZones = zones;
  if (inTauri()) {
    try { window.__TAURI_INTERNALS__.invoke("set_pet_zones", { zones }); } catch {}
  }
}

/* ---------- 拖拽(记忆位置) + 单击/双击区分 + 精灵表状态机联动 ---------- */
function setupAvatarInteraction() {
  const touch = $("#pet-touch");
  let downPos = null, dragging = false, clickTimer = null;
  const win = tauriWin();

  touch.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    downPos = [e.clientX, e.clientY];
    dragging = false;
  });
  window.addEventListener("mousemove", (e) => {
    if (!downPos || dragging) return;
    if (Math.hypot(e.clientX - downPos[0], e.clientY - downPos[1]) > 6) {
      dragging = true;
      state.dragging = true;   // 跟随暂停
      applyTodoVisibility();   // 拖拽中待办卡不显示(走汇合点延迟收, 不必等下一轮悬停判定)
      spriteDragReact(true);   // 拖拽动作(素材含 drag 行时)
      try { win?.startDragging(); } catch {}
    }
  });
  window.addEventListener("mouseup", () => {
    state.dragging = false;
    applyTodoVisibility();   // 拖拽结束解除门控: 光标还停在形象上时折叠头要跟操作条一起回来
    if (dragging) spriteDragReact(false);  // 回 idle
    downPos = null;
    setTimeout(() => dragging = false, 80);
  });

  // 悬停形象或操作条时显示; 离开 600ms 后才隐藏(防移动途中闪烁/点空)。
  // 待办卡与操作条完全同一套节奏: 进 = 显操作条的同时进入待办悬停态, 退 = 共用这 600ms
  // 宽限(卡由 applyTodoVisibility 落 class, 两边同时到点, 看到的就是「一起进一起退」)。
  const ops = $("#pet-ops");
  let opsHide = null;
  const showOps = () => {
    clearTimeout(opsHide);
    ops.classList.remove("hidden");
    pushZones();               // 显形即下发(穿透分区含操作条)
    todoHover = true;          // 进 = 待办折叠头与操作条一起显
    applyTodoVisibility();
  };
  const lateHide = () => {
    clearTimeout(opsHide);
    opsHide = setTimeout(() => { ops.classList.add("hidden"); pushZones(); }, 600);
    todoHover = false;         // 退 = 待办卡同步开始 600ms 宽限(hidden 由汇合点落)
    applyTodoVisibility();
  };
  touch.addEventListener("mouseenter", showOps);
  touch.addEventListener("mouseleave", lateHide);
  ops.addEventListener("mouseenter", showOps);
  ops.addEventListener("mouseleave", lateHide);

  // 待办卡可见时自身也要接得住鼠标: 展开明细后光标要从形象挪到列表上, 进卡续住不收,
  // 出卡重新排程 600ms(写法同 showOps/lateHide)。卡收起时 pointer-events 随 .hidden 关掉, 不会误触。
  const todoCard = $("#todo-card");
  todoCard.addEventListener("mouseenter", () => { todoHover = true; applyTodoVisibility(); });
  todoCard.addEventListener("mouseleave", () => { todoHover = false; applyTodoVisibility(); });

  touch.addEventListener("click", () => {
    if (dragging) return;
    clearTimeout(clickTimer);
    clickTimer = setTimeout(() => {
      // 单击 = 播放互动动作; 没有互动素材就晃一下示意(不弹主窗口)
      if (!spriteClickReact()) wiggle();
    }, 270);
  });
  touch.addEventListener("dblclick", () => {
    clearTimeout(clickTimer);
    spriteClickReact();
    quickAdd();
  });

  $("#op-chat").onclick = () => showMain();
  // 整个头部都可点切换展开/收起(▾ 只是头部里的部件, 靠冒泡统一处理, 不再单独绑 onclick)。
  // 注: 点外关闭走的是 document 的 mousedown, 这里的 stopPropagation 拦不到它 ——
  // 表单开着时点头部 = mousedown 先关表单、click 再切展开, 顺序合理, 无需额外处理。
  $("#todo-card .todo-head").onclick = (e) => {
    e.stopPropagation();
    $("#todo-card").classList.toggle("collapsed");
    pushZones();             // 展开/收起改变卡 rect, 立即下发
  };

  // 右键 = 弹出小菜单, 点「关闭宠物」才真正关: 与托盘取消勾选走同一命令(set_pet_mode false)。
  // 弹出位置钳进光标所在的交互区(实测分区缓存 lastZones, 见上方 ZONE_ELS 一节)。
  const ctxMenu = $("#pet-menu");
  ctxMenu.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    e.stopPropagation();  // 菜单上再右键不重定位、不闪系统菜单
  });
  document.addEventListener("contextmenu", (e) => {
    e.preventDefault();   // 桌宠不长浏览器的手: WebView2 默认菜单(返回/刷新/检查)一律不要
    ctxMenu.classList.remove("hidden");
    pushZones();   // 菜单刚显形, 立即实测下发别等轮询 —— 点击菜单时分区必须已含它
    const w = ctxMenu.offsetWidth, h = ctxMenu.offsetHeight, m = 2;
    const zone = lastZones.find(([zx, zy, zw, zh]) =>
      e.clientX >= zx && e.clientX <= zx + zw && e.clientY >= zy && e.clientY <= zy + zh)
      || lastZones[0] || [0, 0, 0, 0];
    const [zx, zy, zw, zh] = zone;
    ctxMenu.style.left = Math.min(Math.max(zx + m, e.clientX - w / 2), zx + zw - w - m) + "px";
    ctxMenu.style.top = Math.min(Math.max(zy + m, e.clientY - h / 2), zy + zh - h - m) + "px";
  });
  document.addEventListener("mousedown", (e) => {
    if (!ctxMenu.classList.contains("hidden") && !e.target.closest("#pet-menu"))
      ctxMenu.classList.add("hidden");
    // 快速记待办的点外关闭(仿上面的菜单): 只在表单还挂在气泡里时生效
    if (!state.qaOpen || e.target.closest("#bubble")) return;
    if ($("#qa-in")) closeQaAdd();
    else state.qaOpen = false;  // 表单已被 WS 推送顶掉: 旗标过期, 别误关无关消息
  });
  window.addEventListener("blur", () => {
    ctxMenu.classList.add("hidden");
    todoHover = false;   // 失焦必然不在悬停: 别让卡挂着
    applyTodoVisibility();
  });
  $("#menu-close-pet").addEventListener("click", () => {
    ctxMenu.classList.add("hidden");
    if (inTauri()) {
      try { window.__TAURI_INTERNALS__.invoke("set_pet_mode", { on: false }); } catch {}
    }
  });
}
function showMain() {
  if (inTauri()) {
    try { window.__TAURI_INTERNALS__.invoke("show_main_cmd"); } catch {}
  }
}

/* ---------- 位置记忆: 拖动后存 localStorage, 启动恢复 ---------- */
function setupPositionMemory() {
  const win = tauriWin();
  if (!win) return;
  try {
    const saved = JSON.parse(localStorage.getItem("pet_pos") || "null");
    if (saved) (async () => {
      // 换显示器/断扩展坞/改分辨率后, 存的位置可能整个落在屏外: 窗口无任务栏无边框,
      // 掉出去就没有任何 UI 手段找回。按当前显示器钳制, 保底露出一块可抓的区域。
      try {
        let { x, y } = saved;
        const m = await win.currentMonitor();
        if (m) {
          x = Math.min(Math.max(x, m.position.x - 104), m.position.x + m.size.width - 104);
          y = Math.min(Math.max(y, m.position.y - 160), m.position.y + m.size.height - 104);
        }
        win.setPosition(new window.__TAURI__.dpi.PhysicalPosition(x, y));
      } catch {}
    })();
  } catch {}
  let saveT = null;
  try {
    win.onMoved(({ payload }) => {
      clearTimeout(saveT);
      saveT = setTimeout(() => {
        try { localStorage.setItem("pet_pos", JSON.stringify({ x: payload.x, y: payload.y })); } catch {}
      }, 300);
    });
  } catch {}
}

/* ---------- 跟随鼠标: 窗口向光标挪动, 近了停下, 远了切跑步(Shimeji 同思路) ---------- */
function setupFollow() {
  const btn = $("#op-follow");
  if (!inTauri()) { btn.hidden = true; return; }  // 浏览器无全局光标/窗口位移能力
  state.follow = localStorage.getItem("pet_follow") === "1";
  btn.classList.toggle("active", state.follow);
  const toggle = () => {
    state.follow = !state.follow;
    localStorage.setItem("pet_follow", state.follow ? "1" : "0");
    btn.classList.toggle("active", state.follow);
    showBubble(state.follow ? t("pet.followOn") : t("pet.followOff"), 2500);
    if (state.follow) {
      followTick();
      state.followTimer = setInterval(followTick, 100);
    } else followStop();
  };
  btn.onclick = toggle;
  // 全局快捷键 Alt+P(Rust 侧注册): 跟随中宠物追着鼠标跑时, 也能用键盘随时关掉
  try {
    window.__TAURI__?.event?.listen("pet-toggle-follow", () => toggle());
  } catch {}
  if (state.follow) { followTick(); state.followTimer = setInterval(followTick, 100); }
}
// 移动动作选择: 快=跑步优先, 慢=漫步优先; 兼容旧素材的 walk 行
function moveAct(fast) {
  for (const a of (fast ? ["run", "walk", "wander"] : ["wander", "walk", "run"]))
    if (hasAction(a)) return a;
  return null;
}
async function followTick() {
  if (!state.follow || state.dragging || state.privacy) return;  // 输密码时定住不动(不看也不跟)
  try {
    const t = window.__TAURI_INTERNALS__, win = tauriWin();
    const cur = await t.invoke("get_cursor_pos");  // 全局光标物理坐标 [x, y]
    if (!cur) return;
    const pos = await win.outerPosition();
    const dpr = window.devicePixelRatio || 1;
    const z = state.zoom;   // T52: 页面 CSS zoom 后, 页面内逻辑坐标 → 物理像素 = ×dpr×zoom
    // 形象中心 ≈ 窗口逻辑坐标 (230, 356)(与 Rust 点击穿透分区对齐)
    const dx = cur[0] - (pos.x + 230 * dpr * z), dy = cur[1] - (pos.y + 356 * dpr * z);
    const dist = Math.hypot(dx, dy);
    if (Math.abs(dx) > 6 * dpr * z && animOn()) {
      state.sprite.facing = dx < 0 ? -1 : 1;
      applyFacing();
    }
    if (dist < 80 * dpr * z) {  // 到跟前: 停下回待机
      if (animOn() && currentAction() && currentAction() !== "idle") playAction("idle");
      return;
    }
    const far = dist > 240 * dpr * z;  // 远了切跑步
    if (animOn()) {
      const act = moveAct(far);
      if (act && act !== currentAction()) playAction(act);
    }
    const step = (far ? 40 : 16) * dpr;
    await win.setPosition(new window.__TAURI__.dpi.PhysicalPosition(
      Math.round(pos.x + dx / dist * step), Math.round(pos.y + dy / dist * step)));
  } catch {}
}
function followStop() {
  clearInterval(state.followTimer);
  state.followTimer = null;
  if (animOn() && currentAction() && currentAction() !== "idle") playAction("idle");
}

/* ---------- 悠闲漫步: 每隔一阵自己出去遛达一下, 走完回到原地 ---------- */
function setupWander() {
  const schedule = () => {
    clearTimeout(state.wanderTimer);
    state.wanderTimer = setTimeout(stroll, 20000 + Math.random() * 40000);  // 20-60s 随机
  };
  async function stroll() {
    schedule();  // 先排下一次, 本次被跳过也不影响节奏
    if (!inTauri() || state.follow || state.dragging || state.strolling || state.privacy) return;
    if (!hasAction("wander") && !hasAction("walk") && !hasAction("run")) return;  // 没有移动素材
    state.strolling = true;
    try {
      const win = tauriWin(), dpr = window.devicePixelRatio || 1;
      const start = await win.outerPosition();
      const dir = Math.random() < 0.5 ? -1 : 1;
      const z = state.zoom;   // T52: 漫步距离按缩放走, 大猫走大步
      const range = Math.round((60 + Math.random() * 100) * dpr * z);  // 60-160 逻辑像素
      const step = Math.max(Math.round(8 * dpr * z), 1);
      const leg = async (fromOff, toOff) => {  // 走出去 → 走回锚点
        const dirSign = Math.sign(toOff - fromOff);
        for (let off = fromOff + dirSign * step;
             dirSign > 0 ? off <= toOff : off >= toOff; off += dirSign * step) {
          if (state.follow || state.dragging || state.privacy) return;
          const act = moveAct(false);
          if (act && currentAction() !== act) playAction(act);
          if (animOn()) { state.sprite.facing = dirSign; applyFacing(); }
          await win.setPosition(new window.__TAURI__.dpi.PhysicalPosition(
            start.x + off, start.y));
          await new Promise(r => setTimeout(r, 110));
        }
      };
      const off = dir * range;
      await leg(0, off);
      await leg(off, 0);
      if (!state.follow && !state.dragging && animOn() && currentAction() !== "idle") playAction("idle");
    } finally { state.strolling = false; }
  }
  schedule();
}

/* ---------- 启动 ---------- */
/* 事件监听和定时器是一次性的: 在气泡里再点一次"连接"会重新进 start(),
   叠上去就变成"按一次 Alt+P 切换 N 次""每分钟打 N 轮接口"。 */
let wired = false;
function start() {
  if (!wired) {
    wired = true;
    setupAvatarInteraction();
    setupPositionMemory();
    setupFollow();
    setupWander();
    setupShellSignals();
    setInterval(refreshTodos, 60000);
    setInterval(loadPetConfig, 60000);  // 兜底轮询: WS 未连上时配置也能生效
    setInterval(pushZones, 300);        // 分区实测下发(Rust hit_test 150ms 轮询消费; 切 zoom 档后 DOM rect 全变, 下一轮自动校准)
  }
  loadPetConfig();
  refreshTodos();
  connectWS();
  pushZones();   // 启动即校准一次分区, 不等首轮 300ms
}
/* 语言(T53): 桌宠是独立文档, 自己初始化一次; 语言变了重画动态内容(静态标记由 applyLang 处理).
   桌面壳里主窗切语言只写 localStorage, 桌宠窗不会自动收到 —— 靠 60s 的 loadPetConfig 兜底同步,
   这里负责本页已打开时的即时性. */
initI18n();
onLangChange(() => {
  refreshTodos();
  const chip = $("#pet-status");
  if (chip && state.agentPhase && state.agentPhase !== "idle") chip.textContent = t("pet.thinking");
});
if (!state.backend && !inTauri()) state.backend = location.origin;
/* 浏览器里同源就能用, 不必再问一遍地址; 桌面壳(源是 tauri://)才真的需要手填。
   漏了这一句还会让 wsUrl 拿到空 base 拼出 "/ws" 这种非法地址, 一直静默重连。 */
if (state.backend) {
  start();
} else {
  askBackend();
}
