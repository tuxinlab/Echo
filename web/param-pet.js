/* 参数猫(T51): 宠物外观参数化 + canvas 程序化渲染(KuroCat 2D 路线, 零构建零依赖).
   猫 = 一份 JSON 参数(web/param-pet.js 与后端 src/echo/pet/design.py 字段规范一致),
   动作 = 代码驱动(idle 呼吸眨眼 / walk·run·wander 步态 / click 弹簧 / typing 代打 / drag 拖拽),
   没有任何预绘素材 —— 捏参数即得新猫, 所有动作免费.
   渲染防御式: 颜色/数值非法一律回退默认, 坏参数永远画得出一只完整的猫. */
"use strict";

/* ---------- 参数规范(与后端 design.py 同步; 改字段要两边一起改) ---------- */
export const DEFAULT_DESIGN = {
  species: "cat",
  name: "小黑",
  body: "#2f2e2c",
  belly: "#8f8d85",
  pattern: "solid",
  pattern_color: "#4a4845",
  ear_inner: "#d8a2a0",
  eye_left: "#e8c56a",
  eye_right: "#e8c56a",
  pupil: "round",
  tail: "up",
  chubbiness: 1.0,
  spots: [],
};

/* 内置预设: 设置页缩略图即点即用; pet_design 为空时运行时取第一个 */
export const PET_PRESETS = [
  { id: "hei", name: "小黑", design: DEFAULT_DESIGN },
  {
    id: "ju", name: "大橘",
    design: { ...DEFAULT_DESIGN, name: "大橘", body: "#e8933c", belly: "#f3e2c8",
      pattern: "tabby", pattern_color: "#b56a1e", eye_left: "#a5c455", eye_right: "#a5c455" },
  },
  {
    id: "siam", name: "暹罗",
    design: { ...DEFAULT_DESIGN, name: "暹罗", body: "#e8dcc8", belly: "#f2ead9",
      pattern: "siamese", pattern_color: "#6b5342", ear_inner: "#b98d84",
      eye_left: "#5f9dd4", eye_right: "#5f9dd4", tail: "up" },
  },
  {
    id: "san", name: "三花",
    design: { ...DEFAULT_DESIGN, name: "三花", body: "#f0ece2", belly: "#f8f5ee",
      pattern: "calico", pattern_color: "#d98f4a", ear_inner: "#e0a8a4",
      eye_left: "#c9a24a", eye_right: "#c9a24a", tail: "curled" },
  },
  {
    id: "nai", name: "奶牛",
    design: { ...DEFAULT_DESIGN, name: "奶牛", body: "#2b2a28", belly: "#f0ece2",
      pattern: "tuxedo", pattern_color: "#f0ece2", ear_inner: "#e0a8a4",
      eye_left: "#7ab3d4", eye_right: "#c98d5e", tail: "fluffy" },
  },
];

const HEX = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;
const PATTERNS = ["solid", "tuxedo", "tabby", "calico", "siamese"];
const PUPILS = ["round", "slit"];
const TAILS = ["up", "curled", "fluffy"];
/* 参数猫支持的全部动作(比素材路线全: 跟随/漫步/代打/拖拽都有原生动作) */
export const PARAM_ACTIONS = ["idle", "walk", "wander", "run", "click", "drag", "typing"];

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const color = (v, fb) => (typeof v === "string" && HEX.test(v) ? v : fb);
const num = (v, fb) => (typeof v === "number" && isFinite(v) ? v : fb);

/* 防御式归一: 与后端 normalize_design 同规则 —— 采纳合法项, 非法回退默认 */
export function normalizeDesign(raw) {
  const d = { ...DEFAULT_DESIGN, spots: [] };
  if (!raw || typeof raw !== "object") return d;
  for (const f of ["body", "belly", "pattern_color", "ear_inner", "eye_left", "eye_right"])
    d[f] = color(raw[f], d[f]);
  if (PATTERNS.includes(raw.pattern)) d.pattern = raw.pattern;
  if (PUPILS.includes(raw.pupil)) d.pupil = raw.pupil;
  if (TAILS.includes(raw.tail)) d.tail = raw.tail;
  if (typeof raw.chubbiness === "number" && isFinite(raw.chubbiness))
    d.chubbiness = clamp(raw.chubbiness, 0.7, 1.4);
  if (typeof raw.name === "string" && raw.name.trim()) d.name = raw.name.trim().slice(0, 12);
  if (Array.isArray(raw.spots)) {
    d.spots = raw.spots.slice(0, 8).map(s => (typeof s !== "object" || !s) ? null : ({
      x: clamp(num(s.x, 0.5), 0, 1), y: clamp(num(s.y, 0.5), 0, 1),
      r: clamp(num(s.r, 0.12), 0.03, 0.5),
      color: color(s.color, d.pattern_color),
    })).filter(Boolean);
  }
  return d;
}

/* ---------- 绘制: 逻辑坐标 128×128, 原点 = 底边中心, +y 向下 ---------- */
const BOX = 128;           // 形象触控区尺寸(与 pet.css/hit_test 分区对齐)
const SS = 2;              // 画布超采样倍率(256 背衬画 128 逻辑, 边缘锐利)

function ell(ctx, x, y, rx, ry, fill) {
  ctx.beginPath();
  ctx.ellipse(x, y, Math.max(rx, 0.1), Math.max(ry, 0.1), 0, 0, Math.PI * 2);
  ctx.fillStyle = fill;
  ctx.fill();
}
function tri(ctx, pts, fill) {
  ctx.beginPath();
  ctx.moveTo(pts[0][0], pts[0][1]);
  for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
  ctx.closePath();
  ctx.fillStyle = fill;
  ctx.fill();
}
/* 三角形耳朵: base 为底边中点, 宽 w 高 h, 外倾 tilt(负=左耳向外) */
function ear(ctx, bx, by, w, h, tilt, outer, inner) {
  const s = Math.sign(tilt) || 1;
  tri(ctx, [[bx - w, by], [bx + w, by], [bx + w * s + tilt * 1.6, by - h]], outer);
  tri(ctx, [[bx - w * 0.45, by - 1], [bx + w * 0.45, by - 1],
            [bx + w * 0.28 * s + tilt * 1.3, by - h * 0.55]], inner);
}

/* 眨眼: 周期性快速闭合(确定性的伪随机, 每只猫观感一致) */
function eyeOpen(t, period) {
  const b = ((t % period) + period) % period;
  return b < 0.12 ? 0.1 : 1;
}

/* 主体绘制. t 秒 / actAge 当前动作已持续秒数 / facing ±1 */
export function drawCat(ctx, design, t, action, actAge, facing) {
  const c = clamp(num(design.chubbiness, 1), 0.7, 1.4);
  const body = color(design.body, DEFAULT_DESIGN.body);
  const belly = color(design.belly, DEFAULT_DESIGN.belly);
  const pc = color(design.pattern_color, DEFAULT_DESIGN.pattern_color);
  const earIn = color(design.ear_inner, DEFAULT_DESIGN.ear_inner);

  /* 姿态参数: 各动作改这几项, 画法保持单一 */
  let breathe = 1, bob = 0, lean = 0, crouch = 0, squash = 0;
  let legSwing = 0, legLift = 0, pawWave = 0, earDroop = 0, happy = false;
  let gait = 0;             // 步频(rad/s), 0 = 不走
  let pawAlt = 0;           // 代打的前爪交替频率
  switch (action) {
    case "walk":  gait = 6.2; bob = 1.6; break;
    case "wander": gait = 4.6; bob = 1.2; break;
    case "run":   gait = 12; bob = 2.6; lean = 0.07; break;
    case "click": { // 单次弹簧: 压扁 → 回弹 → 归位, 0.45s 演完
      const k = clamp(actAge / 0.45, 0, 1);
      squash = 0.22 * Math.sin(Math.min(k, 1) * Math.PI) * (1 - k * 0.55);
      happy = true;
      pawWave = k < 0.7 ? Math.sin(actAge * 18) * 0.5 : 0;
      break;
    }
    case "typing": crouch = 4; pawAlt = 1; happy = false; break;
    case "drag":  earDroop = 0.5; legLift = -1; legSwing = Math.sin(t * 3) * 0.25; break;
    default:      breathe = 1 + Math.sin(t * 2.2) * 0.018; // idle
  }
  if (gait) bob = Math.abs(Math.sin(t * gait * 0.5)) * bob;   // 步伐起伏
  const tailSway = Math.sin(t * (gait ? gait * 0.9 : 1.7)) * (gait ? 0.28 : 0.14);

  ctx.save();
  ctx.scale(facing, 1);
  ctx.translate(0, bob + crouch);
  if (lean) ctx.rotate(lean * facing);   // 奔跑前倾(朝向已含在 scale 里, 转角要反向)
  ctx.rotate(lean);

  const bodyCy = -26, bodyRx = 30 * c, bodyRy = 24 * c;
  const headCy = bodyCy - bodyRy - 7 + (action === "typing" ? 2.5 : 0);
  const headR = 22 * c;

  /* ── 尾巴(画在最底层) ── */
  const tailX = -bodyRx * 0.85, tailY = bodyCy - 2;
  ctx.strokeStyle = body;
  ctx.lineCap = "round";
  if (design.tail === "fluffy") {
    ctx.lineWidth = 9;
    ctx.beginPath();
    ctx.moveTo(tailX, tailY);
    ctx.quadraticCurveTo(tailX - 20, tailY - 6 + tailSway * 14, tailX - 26, tailY - 30 + tailSway * 10);
    ctx.stroke();
    ctx.strokeStyle = pc; ctx.lineWidth = 4;   // 尾尖花纹色
    ctx.beginPath();
    ctx.moveTo(tailX - 25, tailY - 25 + tailSway * 10);
    ctx.quadraticCurveTo(tailX - 26, tailY - 29 + tailSway * 10, tailX - 26, tailY - 32 + tailSway * 10);
    ctx.stroke();
  } else if (design.tail === "curled") {
    ctx.lineWidth = 7;
    ctx.beginPath();
    ctx.moveTo(tailX, tailY);
    ctx.quadraticCurveTo(tailX - 24, tailY - 4, tailX - 22, tailY - 22 + tailSway * 8);
    ctx.quadraticCurveTo(tailX - 20, tailY - 36 + tailSway * 8, tailX - 8, tailY - 34 + tailSway * 8);
    ctx.stroke();
  } else { // up
    ctx.lineWidth = 7;
    ctx.beginPath();
    ctx.moveTo(tailX, tailY);
    ctx.quadraticCurveTo(tailX - 12, tailY - 18 + tailSway * 16, tailX - 4, tailY - 40 + tailSway * 22);
    ctx.stroke();
  }

  /* ── 后腿/身体/前腿 ── */
  const legY = -10;
  const drawLeg = (lx, swing, lift) => {
    ctx.save();
    ctx.translate(lx, legY);
    ctx.rotate(swing);
    ell(ctx, 0, 10 + (lift < 0 ? 2 : 0), 6.5 * c, 11 + (lift < 0 ? 2 : 0), body);
    ctx.restore();
  };
  // 后腿(身侧, 随步态小幅摆), 前腿(步态交替 / 代打高频交替 / click 挥手)
  const sw = gait ? Math.sin(t * gait) * 0.3 : legSwing;
  drawLeg(-bodyRx * 0.62, sw, legLift);
  drawLeg(bodyRx * 0.62, -sw, legLift);
  ell(ctx, 0, bodyCy, bodyRx, bodyRy * breathe * (1 - squash * 0.6), body);   // 身体
  // 前胸/腹部浅色
  ell(ctx, 0, bodyCy + bodyRy * 0.32, bodyRx * 0.6, bodyRy * 0.52 * breathe, belly);
  if (design.pattern === "tuxedo") {  // 奶牛/燕尾服: 白胸白爪
    ell(ctx, 0, bodyCy + bodyRy * 0.38, bodyRx * 0.52, bodyRy * 0.5 * breathe, pc);
  }
  // 花纹(裁剪进身体轮廓, 不出界)
  ctx.save();
  ctx.beginPath();
  ctx.ellipse(0, bodyCy, bodyRx, bodyRy * breathe, 0, 0, Math.PI * 2);
  ctx.clip();
  if (design.pattern === "tabby") {
    ctx.fillStyle = pc;
    for (let i = -2; i <= 2; i++) {
      ctx.beginPath();
      ctx.ellipse(i * bodyRx * 0.38, bodyCy - bodyRy * 0.55, 4.5 * c, 10, 0, 0, Math.PI * 2);
      ctx.fill();
    }
  } else if (design.pattern === "calico") {
    ell(ctx, -bodyRx * 0.5, bodyCy - 8, 13 * c, 11 * c, pc);
    ell(ctx, bodyRx * 0.45, bodyCy + 2, 11 * c, 10 * c, "#4a443e");
    ell(ctx, bodyRx * 0.1, bodyCy - bodyRy * 0.7, 9 * c, 7 * c, belly);
  } else if (design.pattern === "siamese") {
    ctx.fillStyle = pc;   // 驱干后端重点色
    ctx.beginPath();
    ctx.ellipse(-bodyRx * 0.35, bodyCy + 4, bodyRx * 0.7, bodyRy * 0.85, 0, 0, Math.PI * 2);
    ctx.fill();
  }
  for (const s of design.spots) {   // 自定义斑点
    ell(ctx, (s.x - 0.5) * 2 * bodyRx * 0.8, bodyCy + (s.y - 0.5) * 2 * bodyRy * 0.7,
        s.r * 46 * c, s.r * 40 * c, s.color);
  }
  ctx.restore();

  // 前腿(画在身体之上, 视觉在前)
  const pawColor = design.pattern === "tuxedo" ? pc : body;
  const frontSwing = gait ? Math.sin(t * gait + Math.PI) * 0.32 : 0;
  const drawFront = (lx, swing) => {
    ctx.save();
    ctx.translate(lx, -8);
    ctx.rotate(swing);
    ell(ctx, 0, 8, 6 * c, 9, pawColor);
    ctx.restore();
  };
  if (pawAlt) {  // 代打: 两爪高频交替下按
    const l = Math.sin(t * 11) > 0, r = !l;
    drawFront(-11 * c, l ? -0.5 : 0);
    drawFront(11 * c, r ? 0.5 : 0);
  } else if (action === "click") {  // 挥手
    drawFront(-11 * c, 0);
    drawFront(11 * c, -1.1 + pawWave);
  } else {
    drawFront(-11 * c, frontSwing);
    drawFront(11 * c, -frontSwing);
  }

  /* ── 头部 ── */
  const head = (ctx2) => {
    // 耳朵(拖拽/落下时耷拉)
    const droop = earDroop * 6;
    ear(ctx2, -13 * c, headCy - headR * 0.72, 7.5 * c, 15 * c, -3 + droop, body, earIn);
    ear(ctx2, 13 * c, headCy - headR * 0.72, 7.5 * c, 15 * c, 3 - droop, body, earIn);
    // 暹罗: 耳朵整体重点色
    if (design.pattern === "siamese") {
      ear(ctx2, -13 * c, headCy - headR * 0.72, 7.5 * c, 15 * c, -3 + droop, pc, pc);
      ear(ctx2, 13 * c, headCy - headR * 0.72, 7.5 * c, 15 * c, 3 - droop, pc, pc);
    }
    ell(ctx2, 0, headCy, headR, headR * 0.92 * breathe, body);
    ctx2.save();
    ctx2.beginPath();
    ctx2.ellipse(0, headCy, headR, headR * 0.92 * breathe, 0, 0, Math.PI * 2);
    ctx2.clip();
    if (design.pattern === "tabby") {   // 额头条纹
      ctx2.fillStyle = pc;
      for (let i = -1; i <= 1; i++) {
        ctx2.beginPath();
        ctx2.ellipse(i * 7 * c, headCy - headR * 0.85, 2.6 * c, 8, i * 0.25, 0, Math.PI * 2);
        ctx2.fill();
      }
    } else if (design.pattern === "calico") {   // 头顶斑块
      ell(ctx2, -headR * 0.5, headCy - headR * 0.45, 10 * c, 9 * c, pc);
      ell(ctx2, headR * 0.45, headCy - headR * 0.4, 8 * c, 7 * c, "#4a443e");
    } else if (design.pattern === "siamese") {  // 面罩
      ell(ctx2, 0, headCy + headR * 0.34, headR * 0.72, headR * 0.5, pc);
    }
    for (const s of design.spots) {     // 斑点也上头(上半区)
      ell(ctx2, (s.x - 0.5) * 2 * headR * 0.8, headCy - headR * 0.3 + s.y * headR * 0.4,
          s.r * 34 * c, s.r * 28 * c, s.color);
    }
    ctx2.restore();
  };
  head(ctx);

  /* ── 五官 ── */
  const eyeY = headCy - 1, eyeX = 10.5 * c, eyeR = 4.6 * c;
  const open = eyeOpen(t, 4.3);
  const drawEye = (ex, iris) => {
    if (happy) {  // 开心眯眼(^ ^)
      ctx.strokeStyle = "#1c1b19";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(ex, eyeY + 1.5, eyeR * 0.9, Math.PI * 1.15, Math.PI * 1.85);
      ctx.stroke();
      return;
    }
    ell(ctx, ex, eyeY, eyeR, eyeR * open, iris);
    ctx.fillStyle = "#1c1b19";
    ctx.beginPath();
    if (design.pupil === "slit") {
      ctx.ellipse(ex, eyeY + (action === "typing" ? 1 : 0), 1.1 * c, 3.2 * c * open, 0, 0, Math.PI * 2);
    } else {
      ctx.ellipse(ex, eyeY + (action === "typing" ? 1.2 : 0), 2.1 * c, 2.4 * c * open, 0, 0, Math.PI * 2);
    }
    ctx.fill();
    ell(ctx, ex + 1.2, eyeY - 1.4, 1, 0.8 * open, "#f5f2ea");   // 高光
  };
  drawEye(-eyeX, color(design.eye_left, DEFAULT_DESIGN.eye_left));
  drawEye(eyeX, color(design.eye_right, DEFAULT_DESIGN.eye_right));
  // 鼻+嘴(ω)
  tri(ctx, [[-2.2, headCy + 6.5], [2.2, headCy + 6.5], [0, headCy + 9]], earIn);
  ctx.strokeStyle = "#5a564f";
  ctx.lineWidth = 1.1;
  ctx.beginPath();
  ctx.arc(-2.6, headCy + 10.5, 2.6, -Math.PI * 0.15, Math.PI * 0.85);
  ctx.arc(2.6, headCy + 10.5, 2.6, Math.PI * 0.15, Math.PI * 0.85, true);
  ctx.stroke();
  // 胡须
  ctx.strokeStyle = "rgba(240,238,230,.75)";
  ctx.lineWidth = 0.9;
  for (const sgn of [-1, 1]) {
    for (let i = 0; i < 3; i++) {
      ctx.beginPath();
      ctx.moveTo(sgn * (headR * 0.62), headCy + 5 + i * 2.6);
      ctx.lineTo(sgn * (headR + 9), headCy + 3 + i * 3.6);
      ctx.stroke();
    }
  }
  ctx.restore();
}

/* 静态一帧(设置页缩略图): 取 idle 姿态的固定时刻 */
export function drawPreview(canvas, design) {
  const ctx = canvas.getContext("2d");
  const w = canvas.width, h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  const s = Math.min(w, h) / BOX * 0.92;
  ctx.save();
  ctx.translate(w / 2, h - (h - BOX * s) / 2 - 4);
  ctx.scale(s, s);
  drawCat(ctx, normalizeDesign(design), 0.9, "idle", 1, 1);
  ctx.restore();
}

/* ---------- 运行时: RAF 循环驱动 ---------- */
export class ParamPet {
  constructor(canvas) {
    this.cv = canvas;
    this.cv.width = BOX * SS;
    this.cv.height = BOX * SS;
    this.ctx = canvas.getContext("2d");
    this.design = normalizeDesign(null);
    this.action = "idle";
    this.actT0 = 0;
    this.facing = 1;
    this._running = false;
    this._t0 = 0;
    this._loop = (now) => {
      if (!this._running) return;
      this._frame(now);
      requestAnimationFrame(this._loop);
    };
    // 页面从隐藏恢复可见时 RAF 会自己续上; 但"隐藏期间设了新设计/新动作"必须补一帧,
    // 否则用户切回来看到的还是旧画面(桌宠窗口一出生就 hidden: 首帧必须同步渲染, 见 start())
    this._onVis = () => { if (!document.hidden) this.render(); };
    document.addEventListener("visibilitychange", this._onVis);
  }
  set(design) { this.design = normalizeDesign(design); }
  setAction(name) {
    if (!PARAM_ACTIONS.includes(name)) name = "idle";
    if (name !== this.action) { this.action = name; this.actT0 = performance.now(); }
  }
  setFacing(d) { if (d) this.facing = d < 0 ? -1 : 1; }
  /** 同步画一帧(不依赖 RAF): 隐藏标签页里 RAF 完全不触发, 只靠循环会得到一块空画布。 */
  render(now = performance.now()) { this._frame(now, true); }
  start() {
    this._t0 = performance.now();
    this.render(this._t0);   // 首帧同步出图 —— 桌宠窗初始 visible:false, 等 RAF 会一直空白
    if (this._running) return;
    this._running = true;
    requestAnimationFrame(this._loop);
  }
  stop() {
    this._running = false;
    document.removeEventListener("visibilitychange", this._onVis);
  }
  _frame(now, force = false) {
    const t = (now - this._t0) / 1000;
    let actAge = (now - this.actT0) / 1000;
    if (this.action === "click" && actAge > 0.55) { this.action = "idle"; actAge = 1; }  // 单次动作演完回待机
    // 隐藏时冻结动画省电, 但强制帧(首帧/可见性恢复)照画
    if (document.hidden && !force && this._drawn && this.action === this._drawnAction) return;
    this._drawn = true;
    this._drawnAction = this.action;
    const ctx = this.ctx;
    ctx.setTransform(SS, 0, 0, SS, 0, 0);
    ctx.clearRect(0, 0, BOX, BOX);
    ctx.save();
    ctx.translate(BOX / 2, BOX - 6);
    drawCat(ctx, this.design, t, this.action, actAge, this.facing);
    ctx.restore();
  }
}
