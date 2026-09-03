/* Echo 桌宠逻辑: 形象动画+拖拽(记忆位置) + 待办常显 + WS 气泡(免打扰) + 快速记待办 + 唤起主窗.
   与主界面共用后端地址(localStorage 同源共享). */
"use strict";

const $ = (s) => document.querySelector(s);
const state = {
  backend: localStorage.getItem("echo_backend") || "",
  token: localStorage.getItem("echo_token") || "",
  ws: null,
  wsBackoff: 2000,
  dnd: { start: "", end: "" },  // 免打扰时段
  sprite: {                      // 精灵表动画引擎(hatch-pet 路线)
    on: false, meta: null, url: "",
    action: null, frame: 0, timer: null, onceEnd: null,
  },
};
const inTauri = () => !!(window.__TAURI_INTERNALS__ || window.__TAURI__);
const tauriWin = () => window.__TAURI__?.window?.getCurrentWindow?.();
const apiUrl = (p) => `${state.backend}/api${p}`;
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
  };
}
async function loadPetConfig() {
  try {
    const r = await fetch(apiUrl("/config"), { headers: headers(false) });
    if (!r.ok) return;
    const cfg = await r.json();
    // 静态形象: 配置了用附件, 否则明确回退默认
    $("#pet-avatar").src = cfg.persona?.avatar_id
      ? `${state.backend}/api/files/${cfg.persona.avatar_id}`
      : "assets/pet-default.png";
    state.dnd = {
      start: (cfg.persona?.dnd_start || "").trim(),
      end: (cfg.persona?.dnd_end || "").trim(),
    };
    // 精灵表动画(hatch-pet 路线): sheet 附件 + pet.json 元数据
    if (cfg.persona?.pet_sheet_id && cfg.persona?.pet_meta) {
      const sig = `${cfg.persona.pet_sheet_id}|${cfg.persona.pet_meta}`;
      if (state.sprite.on && state.sprite.sig === sig) return;  // 无变化不重启动画
      try {
        const meta = JSON.parse(cfg.persona.pet_meta);
        state.sprite.sig = sig;
        startSpriteMode(`${state.backend}/api/files/${cfg.persona.pet_sheet_id}`, meta);
      } catch (e) { console.warn("pet.json 解析失败, 回退静态形象", e); }
    } else if (state.sprite.on) {
      // 配置里已清除精灵表 → 回退静态
      state.sprite.on = false;
      clearInterval(state.sprite.timer);
      $("#pet-sprite").hidden = true;
      $("#pet-avatar").style.visibility = "";
      $("#pet-touch").classList.remove("sheet-mode");
    }
  } catch {}
}

/* ---------- 精灵表引擎: 状态机 idle/click/drag, 按行按帧切换 ---------- */
function startSpriteMode(sheetUrl, meta) {
  if (!meta?.frame?.w || !meta?.actions?.length) return;
  state.sprite = { ...state.sprite, on: true, meta, url: sheetUrl };
  const el = $("#pet-sprite");
  el.hidden = false;
  $("#pet-avatar").style.visibility = "hidden";
  $("#pet-touch").classList.add("sheet-mode");  // 停用静态浮动, 动画自带动作
  el.style.width = `${meta.frame.w}px`;
  el.style.height = `${meta.frame.h}px`;
  el.style.backgroundImage = `url("${sheetUrl}")`;
  // 缩放适配触控区(128px), 底部对齐
  const scale = Math.min(128 / meta.frame.w, 128 / meta.frame.h, 1);
  el.style.transformOrigin = "bottom center";
  el.style.transform = `scale(${scale})`;
  playAction("idle");
}
function drawSpriteFrame() {
  const s = state.sprite;
  const col = s.frame % s.action.frames;
  $("#pet-sprite").style.backgroundPosition =
    `-${col * s.meta.frame.w}px -${s.action.row * s.meta.frame.h}px`;
}
function playAction(name, { once = false, onEnd = null } = {}) {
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

/* ---------- 免打扰: 时段内气泡/摇摆静默, 消息仍入库 ---------- */
function inDND() {
  if (!state.dnd.start || !state.dnd.end) return false;
  const toMin = (s) => { const [h, m] = s.split(":").map(Number); return (h || 0) * 60 + (m || 0); };
  const now = new Date();
  const cur = now.getHours() * 60 + now.getMinutes();
  const a = toMin(state.dnd.start), b = toMin(state.dnd.end);
  return a <= b ? (cur >= a && cur < b) : (cur >= a || cur < b);
}

/* ---------- 待办常显 ---------- */
async function refreshTodos() {
  try {
    const r = await fetch(apiUrl("/tasks?status=open"), { headers: headers(false) });
    if (!r.ok) return;
    const tasks = await r.json();
    const card = $("#todo-card");
    card.classList.toggle("hidden", !tasks.length);
    $("#todo-count").textContent = tasks.length ? `${tasks.length} 件` : "";
    const now = Date.now();
    $("#todo-items").innerHTML = tasks.slice(0, 8).map(t => {
      const overdue = t.due_at && new Date(t.due_at) < now;
      const due = t.due_at
        ? `<span class="t-due">${overdue ? "⚠ " : ""}${t.due_at.slice(5, 10).replace("-", "/")}</span>` : "";
      return `<li class="${overdue ? "overdue" : ""}" data-id="${t.id}">
        <button class="t-done" title="完成">✓</button>
        <span>${escapeHtml(t.title)}</span>${due}</li>`;
    }).join("");
    $("#todo-items").querySelectorAll(".t-done").forEach(b => {
      b.onclick = async (e) => {
        e.stopPropagation();
        const li = b.closest("li");
        li.classList.add("done-now");
        await fetch(apiUrl(`/tasks/${li.dataset.id}`), {
          method: "PATCH", headers: headers(),
          body: JSON.stringify({ status: "done" }),
        });
        setTimeout(refreshTodos, 400);
      };
    });
  } catch {}
}

/* ---------- 气泡 ---------- */
function showBubble(html, ms = 8000) {
  const b = $("#bubble");
  b.innerHTML = html;
  b.classList.remove("hidden");
  wiggle();
  clearTimeout(b._t);
  b._t = setTimeout(() => b.classList.add("hidden"), ms);
}
function wiggle() {
  const a = $("#pet-touch");
  a.classList.remove("wiggle");
  void a.offsetWidth;
  a.classList.add("wiggle");
}

/* ---------- 快速记待办: 双击形象, 内联输入 ---------- */
function quickAdd() {
  showBubble(`记点什么?<br>
    <input id="qa-in" style="width:100%;margin-top:4px" placeholder="要做的事, 回车确认">
    <div class="bb-hint">支持 "事情 @2026-09-10" 带截止日</div>`, 60000);
  const input = $("#qa-in");
  input.focus();
  input.addEventListener("keydown", async (e) => {
    if (e.key !== "Enter" || !input.value.trim()) return;
    const v = input.value.trim();
    let title = v, due = null;
    const m = v.match(/^(.*?)\s*@\s*(\d{4}-\d{2}-\d{2})$/);
    if (m) { title = m[1]; due = m[2]; }
    try {
      await fetch(apiUrl("/tasks"), {
        method: "POST", headers: headers(),
        body: JSON.stringify({ title, due_at: due }),
      });
      $("#bubble").classList.add("hidden");
      showBubble("已记下 ✓", 3000);
      refreshTodos();
    } catch (err) {
      showBubble(`没记上: ${escapeHtml(err.message)}`, 5000);
    }
  });
}

/* ---------- WS 推送 ---------- */
function connectWS() {
  if (!state.backend) return;
  const wsUrlBase = state.backend.replace(/^http/, "ws");
  try {
    state.ws = new WebSocket(
      `${wsUrlBase}/ws${state.token ? `?token=${encodeURIComponent(state.token)}` : ""}`);
  } catch { setTimeout(connectWS, state.wsBackoff); return; }
  state.ws.onmessage = (m) => {
    if (m.data === "ping") { state.ws.send("pong"); return; }
    let ev; try { ev = JSON.parse(m.data); } catch { return; }
    if (ev.type === "trigger" && ev.content) {
      if (inDND()) return;  // 免打扰: 静默, 消息已在「Echo 提醒」会话里
      showBubble(`<b>${escapeHtml(ev.name || "Echo")}</b><br>${escapeHtml(String(ev.content).slice(0, 160))}`, 12000);
    } else if (ev.type === "config") {
      loadPetConfig();  // 主窗口改了配置 → 形象/免打扰热更新
    }
  };
  state.ws.onclose = () => { state.wsBackoff = Math.min(state.wsBackoff * 2, 30000); setTimeout(connectWS, state.wsBackoff); };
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
      spriteDragReact(true);   // 拖拽动作(素材含 drag 行时)
      try { win?.startDragging(); } catch {}
    }
  });
  window.addEventListener("mouseup", () => {
    if (dragging) spriteDragReact(false);  // 回 idle
    downPos = null;
    setTimeout(() => dragging = false, 80);
  });

  touch.addEventListener("click", () => {
    if (dragging) return;
    clearTimeout(clickTimer);
    clickTimer = setTimeout(() => {
      // 素材含 click 动作: 播放一次互动; 否则回退为唤起主窗
      if (!spriteClickReact()) showMain();
    }, 270);
  });
  touch.addEventListener("dblclick", () => {
    clearTimeout(clickTimer);
    spriteClickReact();
    quickAdd();
  });

  $("#op-chat").onclick = () => showMain();
  $("#op-window").onclick = async () => {
    if (inTauri()) { try { await window.__TAURI_INTERNALS__.invoke("set_pet_mode", { on: false }); } catch {} }
  };
  $("#todo-toggle").onclick = (e) => {
    e.stopPropagation();
    $("#todo-card").classList.toggle("collapsed");
  };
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
    if (saved) win.setPosition(new window.__TAURI__.dpi.PhysicalPosition(saved.x, saved.y));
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

/* ---------- 启动 ---------- */
function start() {
  loadPetConfig();
  refreshTodos();
  connectWS();
  setupAvatarInteraction();
  setupPositionMemory();
  setInterval(refreshTodos, 60000);
  setInterval(loadPetConfig, 60000);  // 兜底轮询: WS 未连上时配置也能生效
}
if (state.backend) {
  start();
} else {
  askBackend();
}
