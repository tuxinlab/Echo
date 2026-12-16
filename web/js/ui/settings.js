/* 设置(整页视图): 左侧分类导航 + 右侧内容区, 一次只渲染一个分类。
   每个分类独立保存 —— 后端 PUT /api/config 的 apply_edit 按分区做字段级合并
   ({**cur.model_dump(), **data}), 未提交的字段保留原值, 分页保存互不覆盖。 */
import { api } from "../api.js";
import { $, confirmBox, esc, fmtRel, showSkeleton, toast, withBusy } from "../dom.js";
import { ic } from "../icons.js";
import { FONT_SIZES, currentFs, setFontScale } from "../typography.js";
import { currentTheme, setTheme } from "../theme.js";
import { state, inTauri } from "../store.js";
import { toggleWebPush } from "../push.js";
import { ackPushDot, refreshPushDot } from "./pushdot.js";
import { openSetup } from "./setup.js";
import { modelSection } from "./models.js";
import { DEFAULT_DESIGN, PET_PRESETS, drawPreview, normalizeDesign } from "../../param-pet.js";
import { LANG_NATIVE_NAMES, SUPPORTED_LANGS, getLang, onLangChange, setLang, t } from "../i18n.js";

let CFG = null;  // 最近一次 GET /api/config
let settingsSeq = 0;   // 切分类/发请求的竞态守卫: 晚到的旧响应不能把旧数据盖回新分类页
let cfgSeq = 0;        // /config 请求自己的竞态守卫(旧配置不得覆盖新分类页)
let activeCat = "status";
let petVisBound = false;   // 桌宠显隐事件监听只挂一次(页面重渲染不重复绑)

/* ---------- 更新卡片(桌面壳) ----------
   壳是一套状态机(idle/checking/available/downloading/ready/installing/error),
   经 update-status 事件推给这里渲染 —— 下载进度、立即安装/稍后都在这一张卡里,
   不再弹无属主的原生对话框(以前下载失败只剩一行系统错误, 用户看不到进度)。 */
let updateBound = false;   // update-status 事件只挂一次, 回调自己重新抓当前 DOM

function fmtMb(n) { return n ? Math.round(n / 1048576) : "?"; }

function paintUpdate(st) {
  document.querySelectorAll("[data-update-panel]").forEach((el) => renderUpdatePanel(el, st));
}

function renderUpdatePanel(el, st) {
  const version = st?.version || "";
  const current = st?.current || "";
  const pct = st?.size ? Math.min(100, Math.round(((st.received || 0) / st.size) * 100)) : 0;
  const mb = (n) => (n ? (n / 1048576).toFixed(1) : "?");
  const btn = (id, label, cls = "btn small") => `<button id="${id}" class="${cls}">${esc(label)}</button>`;
  const row = (title, sub, actions, titleCls = "") =>
    `<div class="upd-row"><div class="upd-headtext"><b class="${titleCls}">${title}</b>${
      sub ? `<span>${esc(sub)}</span>` : ""}</div><div class="upd-actions">${actions}</div></div>`;
  switch (st?.phase) {
    case "checking":
      el.innerHTML = row(t("settings.update.checking"), current ? `v${esc(current)}` : "", "");
      break;
    case "available":
      el.innerHTML = row(
        esc(t("settings.update.available", { version, mb: fmtMb(st.size) })),
        current ? t("settings.update.current", { version: current }) : "",
        btn("up-dl", t("settings.update.download"), "btn primary small"));
      break;
    case "downloading":
      el.innerHTML = `<div class="upd-progress">`
        + row(esc(t("settings.update.downloading", { pct })),
              `v${version} · ${mb(st.received)} / ${mb(st.size)} MB`,
              btn("up-cancel", t("settings.update.cancel"), "btn ghost small"))
        + `<div class="update-bar" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"><i style="width:${pct}%"></i></div>`
        + `</div>`;
      break;
    case "ready":
      el.innerHTML = row(
        esc(t("settings.update.ready", { version })),
        t("settings.update.readyHint"),
        btn("up-install", t("settings.update.install"), "btn primary small")
          + btn("up-later", t("settings.update.later"), "btn ghost small"));
      break;
    case "installing":
      el.innerHTML = row(t("settings.update.installing"), version ? `v${esc(version)}` : "", "");
      break;
    case "up_to_date":
      el.innerHTML = row(
        esc(t("settings.update.upToDate", { version: current || version })),
        "",
        btn("up-check", t("settings.local.checkUpdate"), "btn ghost small"));
      break;
    case "error":
      el.innerHTML = row(
        `${esc(t("settings.update.error"))}: ${esc(st.error || "")}`,
        "",
        btn("up-check", t("settings.update.retry"), "btn ghost small"),
        "upd-err");
      break;
    default:
      el.innerHTML = row(
        current ? t("settings.update.current", { version: current }) : "",
        "",
        btn("up-check", t("settings.local.checkUpdate"), "btn ghost small"));
  }
  const tauri = window.__TAURI_INTERNALS__;
  const on = (id, fn) => { const b = el.querySelector("#" + id); if (b) b.onclick = fn; };
  const fail = (e) => toast(`✗ ${e.message}`, "no");
  on("up-check", () => tauri.invoke("update_check").catch(fail));
  on("up-dl", () => tauri.invoke("update_download").catch(fail));
  on("up-cancel", () => tauri.invoke("update_cancel").catch(fail));
  on("up-install", () => tauri.invoke("update_install").catch(fail));
  on("up-later", () => toast(t("settings.update.laterHint"), "ok"));
}

function mountUpdatePanel() {
  const tauri = inTauri() ? window.__TAURI_INTERNALS__ : null;
  if (!tauri) return;
  tauri.invoke("update_status").then(paintUpdate).catch(() => {});
  if (updateBound) return;
  updateBound = true;
  // 托盘「检查更新」: 壳唤出主窗后发 update-open, 这里把页面切到这张卡片
  window.__TAURI__?.event?.listen("update-status", (e) => paintUpdate(e.payload));
  window.__TAURI__?.event?.listen("update-open", () => openSettings("conn"));
}

function field(label, id, value) {
  return `<label class="frow"><span>${label}</span><input id="${id}" value="${esc(value ?? "")}" autocomplete="off"></label>`;
}

/* ---------- ⑦ 运行状态(「关于」组): 只陈述事实, 不放任何会改配置的控件 ----------
   T56 以前这里还挂着 MCP 开关和「更换后端地址」—— 点进来看状态, 却混着要动配置的东西;
   它们归「连接与安全」, 这里只留一个过去的入口。 */
/* 记忆的四种类型: 后端 kind → 人话 */
const KIND_LABEL = [["profile", "settings.memKind.profile"], ["fact", "settings.memKind.fact"],
                    ["episode", "settings.memKind.episode"], ["intention", "settings.memKind.intention"]];

/* 触发器类型的人话: 状态页与提醒页共用同一张表(值仍是后端的 style 标识) */
const TRIG_STYLE_KEYS = {
  morning_brief: "settings.trig.style.morning_brief",
  daily_plan: "settings.trig.style.daily_plan",
  evening_review: "settings.trig.style.evening_review",
  memory_reflection: "settings.trig.style.memory_reflection",
  custom: "settings.trig.style.custom",
};
/* 类型人话表: 提醒页的类型下拉直接展开它; 状态页按 style 查表(不在表里的历史值显示条目名) */

const statusSection = {
  id: "status", icon: "robot", group: "about", get title() { return t("settings.status.title"); },
  get desc() { return t("settings.status.desc"); },
  needsCfg: true,   // 读 CFG.triggers: 把启用的触发器显示成类型人话, 而不是内部名
  async mount(body, seq) {
    const s = await (await api("/settings")).json();
    if (seq !== settingsSeq) return;
    const llm = s.llm.configured ? `<span class="tag-ok">✓ ${esc(s.llm.model)}</span>` : `<span class="tag-no">${t("settings.notConfigured")}</span>`;
    // 「看图/向量检索」只认真的能用: 名字有值 ≠ 配好(看图回退主模型名, 向量检索
    // 还需要端点 Key)——空 Key 时打 ✓ 会骗人, 首次部署的用户真以为已经配好了
    const vision = s.llm.configured && s.llm.vision
      ? `<span class="tag-ok">✓ ${esc(s.llm.vision)}</span>`
      : `<span class="tag-warn">${t(s.llm.vision ? "settings.notConfigured" : "settings.modelVisionOff")}</span>`;
    const embedding = s.embedding.configured
      ? `<span class="tag-ok">✓ ${esc(s.embedding.model || "on")}</span>`
      : `<span class="tag-warn">${t(s.embedding.enabled ? "settings.notConfigured" : "settings.recallKeyword")}</span>`;
    const usage = s.usage ? `<div class="kv"><b>${t("settings.usage")}</b><span>${t("settings.usageLine", { calls: s.usage.calls, tokens: s.usage.completion_tokens || 0 })}</span></div>` : "";
    // 类型人话 + 时间; custom 与后端不认识的历史值都显示条目自己的名字 —— 状态页要认得出"是哪一条"
    const enabledTriggers = (CFG.triggers || []).filter(tr => tr.enabled)
      .map(tr => `${tr.style !== "custom" && TRIG_STYLE_KEYS[tr.style] ? t(TRIG_STYLE_KEYS[tr.style]) : tr.name} ${tr.time}`);
    /* 上面四个磁贴是这一页的视觉重心: 纯键值行看着像一张没做完的表 */
    body.innerHTML = `
      <div class="stat-row">
        <div class="stat"><b>${s.counts.messages}</b><span>${t("settings.messages")}</span><i>${t("settings.stat.messagesHint")}</i></div>
        <div class="stat"><b>${s.counts.memories}</b><span>${t("settings.memories")}</span><i>${t("settings.stat.memoriesHint")}</i></div>
        <div class="stat"><b>${s.counts.open_tasks}</b><span>${t("settings.tasks")}</span><i>${t("settings.stat.tasksHint")}</i></div>
        <div class="stat"><b>${s.usage?.calls ?? 0}</b><span>${t("settings.callsThisRun")}</span><i>${t("settings.stat.callsHint", { n: s.usage?.completion_tokens ?? 0 })}</i></div>
      </div>
      <div class="cfg-block">
        <h3>${t("settings.model.title")}</h3>
        <div class="kv"><b>LLM</b><span>${llm}</span></div>
        <div class="kv"><b>${t("settings.modelVision")}</b><span>${vision}</span></div>
        <div class="kv"><b>${t("models.embedding")}</b><span>${embedding}</span></div>
        <div class="kv"><b>${t("settings.triggers")}</b><span>${enabledTriggers.length ? esc(enabledTriggers.join(" · ")) : t("models.notEnabled")}</span></div>
      </div>
      <div class="cfg-block">
        <h3>${t("settings.data.title")}</h3>
        ${usage}
        <div class="kv"><b>${t("settings.backend")}</b><span class="small">${esc(state.backend || location.origin)}</span></div>
        <div class="kv"><b>${t("settings.version")}</b><span class="small">v${esc(s.version || "?")}</span></div>
        ${inTauri() ? `<div class="update-panel" data-update-panel style="margin-top:10px"></div>` : ""}
        <div class="kv"><b>${t("settings.about.github")}</b><span><a class="mp-link" href="https://github.com/tuxinlab/Echo" target="_blank" rel="noopener noreferrer">github.com/tuxinlab/Echo ↗</a></span></div>
        <div class="kv"><b>${t("settings.auth")}</b><span class="small">${s.auth_required ? t("settings.authBearer") : t("settings.authOff")}</span></div>
        <button id="btn-go-conn" class="btn ghost small">${t("settings.conn.manage")}</button>
      </div>
      <div class="cfg-block wide"><h3>${t("settings.memoryComposition")}</h3>
        <div class="kind-row">${KIND_LABEL.map(([k, key]) => `
          <div class="kind"><b>${s.memory_kinds?.[k] ?? 0}</b><span>${t(key)}</span></div>`).join("")}</div>
        <div class="muted tiny" style="margin-top:10px">${t("settings.memoryCompositionHint")}</div>
      </div>`;
    $("#btn-go-conn").onclick = () => openSettings("conn");
    mountUpdatePanel();
  },
};

/* ---------- ① 外观(本机) ---------- */
const uiSection = {
  id: "ui", icon: "sun", get title() { return t("ui.title"); },
  get desc() { return t("ui.desc"); },
  mount(body) {
    const now = currentFs(), themeNow = currentTheme(), langNow = getLang();
    body.innerHTML = `
      <div class="cfg-block wide"><h3>${t("ui.lang")}</h3>
        <div class="lang-cards" id="ui-lang" role="radiogroup" aria-label="${esc(t("ui.lang"))}">
          ${SUPPORTED_LANGS.map(code => `
            <button type="button" class="lang-card ${code === langNow ? "active" : ""}"
                    data-lang="${code}" role="radio" aria-checked="${code === langNow}">
              <span class="lang-badge">${code === "zh-CN" ? "中" : "EN"}</span>
              <span class="lang-name">${LANG_NATIVE_NAMES[code]}</span>
              <span class="lang-code">${code}</span>
              <svg class="lang-check" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12.5l5.5 5.5L20 6.5"/></svg>
            </button>`).join("")}
        </div>
        <div class="muted tiny" style="margin-top:10px">${t("ui.langDesc")}</div>
      </div>
      <div class="cfg-block"><h3>${t("ui.fontSize")}</h3>
        <div class="seg" id="ui-fs">
          ${FONT_SIZES.map(([px, labelKey]) =>
            `<button type="button" data-fs="${px}" class="${px === now ? "active" : ""}">${t(labelKey)}</button>`).join("")}
        </div>
        <div class="muted tiny" style="margin-top:8px">${t("ui.fsHint")}</div>
      </div>
      <div class="cfg-block"><h3>${t("ui.theme")}</h3>
        <div class="seg" id="ui-theme">
          ${["light", "dark", "system"].map(v =>
            `<button type="button" data-theme-val="${v}" class="${v === themeNow ? "active" : ""}">${t("ui.theme." + v)}</button>`).join("")}
        </div>
        <div class="muted tiny" style="margin-top:8px">${t("ui.themeHint")}</div>
      </div>
      <div class="cfg-block wide"><h3>${t("ui.preview")}</h3>
        <div class="ui-pv">
          <div class="pv-msg user">${t("ui.pvUser")}</div>
          <div class="pv-msg bot"><div>${t("ui.pvBot")}</div>
            <span class="tool-chip">${t("ui.pvTool")}</span></div>
          <div class="pv-task"><span class="tick"></span><span class="rt">${t("ui.pvTask")}</span>
            <span class="when mono">${t("ui.pvWhen")}</span></div>
          <div class="pv-chips"><span class="tool-chip">${t("ui.pvChip")}</span><span class="emotion-chip">${t("emotion.calm")}</span>
            <span class="tag-ok">${t("ui.pvOk")}</span></div>
        </div>
      </div>`;
    // 语言(T53): 切换 → 全局重渲染当前视图(导航/面板文案全部跟着换), 同时把回复语言同步给后端
    $("#ui-lang").querySelectorAll(".lang-card").forEach(b => {
      b.onclick = async () => {
        const code = b.dataset.lang;
        setLang(code);
        // 整页会因语言变化重渲染, 这里只同步一次当前可见状态(aria + active)
        document.querySelectorAll("#ui-lang .lang-card").forEach(x => {
          const on = x === b;
          x.classList.toggle("active", on);
          x.setAttribute("aria-checked", String(on));
        });
        // 回复语言跟随界面(空值=跟随, 显式写入便于后端注入指令)
        try { await putConfig({ persona: { reply_lang: code } }); } catch {}
      };
    });
    $("#ui-fs").querySelectorAll("button").forEach(b => {
      b.onclick = () => {
        setFontScale(+b.dataset.fs);
        $("#ui-fs").querySelectorAll("button").forEach(x => x.classList.toggle("active", x === b));
      };
    });
    // 主题: 交给 theme.js 统一落状态, 它会把左下角图标按钮和这里的 active 一起同步
    $("#ui-theme").querySelectorAll("button").forEach(b => {
      b.onclick = () => setTheme(b.dataset.themeVal);
    });
  },
};

/* ---------- ② 模型 ---------- 见 ui/models.js(供应商档案 + 模型切换) ---------- */

/* ---------- ③ 人设与记忆 ---------- */
/* 数字字段(记忆参数)比文本字段多, 竖排两列排 */
function numField(label, id, value, attrs = "") {
  return `<label class="frow col"><span>${label}</span>
    <input id="${id}" type="number" value="${esc(value ?? "")}" ${attrs}></label>`;
}

const personaSection = {
  id: "persona", icon: "user", get title() { return t("settings.persona.title"); },
  get desc() { return t("settings.persona.desc"); },
  needsCfg: true,
  mount(body, seq) {
    const m = CFG.memory || {};
    body.innerHTML = `
      <div class="cfg-block wide"><h3>${t("settings.persona.prompt")}</h3>
        <label class="frow col"><span>${t("settings.persona.promptLabel")}</span><textarea id="cfg-persona-style" rows="6">${esc(CFG.persona.style)}</textarea></label>
        <div class="muted tiny">${t("settings.persona.promptHint")}</div>
      </div>
      <div class="cfg-block wide"><h3>${t("settings.memory.title")}</h3>
        <label class="frow"><span>${t("settings.memory.backend")}</span>
          <select id="cfg-memory-backend">
            <option value="local" ${m.backend !== "mem0" ? "selected" : ""}>${t("settings.memory.backendLocal")}</option>
            <option value="mem0" ${m.backend === "mem0" ? "selected" : ""}>${t("settings.memory.backendMem0")}</option>
          </select></label>
        <label class="frow sw-row"><span>${t("settings.memory.autoExtract")}</span><input type="checkbox" class="sw" id="cfg-memory-auto_extract" ${m.auto_extract ? "checked" : ""}></label>
        <div class="frow-2">
          ${numField(t("settings.memory.retrievalK"), "cfg-memory-retrieval_k", m.retrieval_k ?? 6, 'min="1" max="20"')}
          ${numField(t("settings.memory.maxCandidates"), "cfg-memory-max_candidates", m.max_candidates ?? 6, 'min="1" max="20"')}
          ${numField(t("settings.memory.vectorThreshold"), "cfg-memory-vector_threshold", m.vector_threshold ?? 0.3, 'step="0.05" min="0" max="1"')}
          ${numField(t("settings.memory.summarizeAfter"), "cfg-memory-summarize_after", m.summarize_after ?? 40, 'min="0"')}
        </div>
        <label class="frow sw-row"><span>${t("settings.memory.queryRewrite")}</span><input type="checkbox" class="sw" id="cfg-memory-query_rewrite" ${m.query_rewrite ? "checked" : ""}></label>
        <div class="muted tiny">${t("settings.memory.hint")}</div>
      </div>
      <button id="btn-save-config" class="btn primary">${t("settings.saveConfig")}</button>
      <div id="cfg-result" class="small"></div>`;
    $("#btn-save-config").onclick = () => withBusy($("#btn-save-config"),
      () => saveConfig(["persona", "memory"]), t("settings.saving"));
    restoreResult();   // 保存会触发重渲染: 把刚才的「✓ 已保存」回填回来, 别让用户以为没点上
  },
};

/* ---------- ④ 提醒与推送 ---------- */
/* 自定义触发器: style=custom 时在行下提供 prompt 编辑(T20) */
function trigPromptRow(prompt) {
  const div = document.createElement("div");
  div.className = "trig-prompt";
  div.innerHTML = `<textarea rows="2" class="t-prompt" placeholder="${esc(t("settings.trig.promptPlaceholder"))}">${esc(prompt || "")}</textarea>`;
  return div.outerHTML;
}
function syncTrigPrompt(row) {
  const isCustom = row.querySelector(".t-style").value === "custom";
  const existing = row.nextElementSibling?.classList.contains("trig-prompt")
    ? row.nextElementSibling : null;
  if (isCustom && !existing) row.insertAdjacentHTML("afterend", trigPromptRow(""));
  if (!isCustom && existing) existing.remove();
}
function removeTrigRow(row) {
  if (row.nextElementSibling?.classList.contains("trig-prompt")) row.nextElementSibling.remove();
  row.remove();
  // 删空后把空态提示放回来: 它只在初始渲染时存在, 添加第一条时被移走 —— 不恢复的话,
  // 删光所有触发器后这块就永远是一张白卡
  const list = $("#trig-list");
  if (list && !list.querySelector(".trig-row") && !list.querySelector(".trig-empty"))
    list.innerHTML = `<div class="trig-empty muted small">${t("settings.trig.empty")}</div>`;
}
/* 触发器的一行: 已有条目与「添加触发器」共用同一份标记(以前两处各写一遍, 已经长得不一样)。
   类型下拉显示人话, value 仍是后端的 style 标识。tr 为空 = 新建一条(默认启用)。 */
function trigRowHtml(tr) {
  const cur = tr || {};
  const on = cur.enabled ?? true;
  return `<div class="trig-row">
        <input class="t-name" value="${esc(cur.name || "")}" placeholder="${esc(t("settings.trig.name"))}" aria-label="${esc(t("settings.trig.name"))}">
        <input class="t-time" type="time" value="${esc(cur.time || "08:30")}" aria-label="${esc(t("settings.trig.time"))}">
        <select class="t-style" aria-label="${esc(t("settings.trig.style"))}">
          ${Object.entries(TRIG_STYLE_KEYS).map(([s, key]) =>
            `<option value="${s}" ${(cur.style || "morning_brief") === s ? "selected" : ""}>${t(key)}</option>`).join("")}
        </select>
        <label class="trig-on"><input type="checkbox" class="t-on sw" ${on ? "checked" : ""}><span>${t("settings.trig.enabled")}</span></label>
        <button type="button" class="btn ghost t-del" title="${esc(t("settings.trig.delete"))}" aria-label="${esc(t("settings.trig.delete"))}">${ic("x", "sm")}</button>
      </div>`;
}
/* 主动性等级 → 人话; 值是后端的档位(ADR-009 的 P0/P1/P2 预算门) */
const PA_LEVEL_KEYS = [
  ["0", "settings.pa.level0"], ["2", "settings.pa.level2"], ["3", "settings.pa.level3"],
  ["4", "settings.pa.level4"], ["5", "settings.pa.level5"],
];
const PUSH_PROVIDERS = [["none", "settings.push.provider.none"], ["ntfy", "settings.push.provider.ntfy"],
                        ["bark", "settings.push.provider.bark"]];
const alertsSection = {
  id: "alerts", icon: "flame", get title() { return t("settings.alerts.title"); },
  get desc() { return t("settings.alerts.desc"); },
  needsCfg: true,
  mount(body, seq) {
    const trigRows = (CFG.triggers || []).map((tr) =>
      `${trigRowHtml(tr)}${tr.style === "custom" ? trigPromptRow(tr.prompt) : ""}`).join("");
    const pa = CFG.proactivity || {};
    body.innerHTML = `
      <div class="cfg-block wide"><h3>${t("settings.trig.title")}</h3>
        <div id="trig-list">${trigRows || `<div class="trig-empty muted small">${t("settings.trig.empty")}</div>`}</div>
        <button id="btn-trig-add" class="btn ghost small">${t("settings.trig.add")}</button>
      </div>
      <div class="cfg-block"><h3>${t("settings.pa.title")}</h3>
        <label class="frow"><span>${t("settings.pa.level")}</span>
          <select id="cfg-proactivity-level">
            ${PA_LEVEL_KEYS.map(([v, key]) => `<option value="${v}" ${String(pa.level ?? 4) === v ? "selected" : ""}>${t(key)}</option>`).join("")}
          </select></label>
        ${numField(t("settings.pa.cooldown"), "cfg-proactivity-p2_cooldown_hours", pa.p2_cooldown_hours ?? 4, 'min="0" max="72" step="1"')}
        ${numField(t("settings.pa.dueAhead"), "cfg-proactivity-due_ahead_min", pa.due_ahead_min ?? 30, 'min="0" max="1440" step="1"')}
        ${numField(t("settings.pa.staleDays"), "cfg-proactivity-stale_days", pa.stale_days ?? 14, 'min="0" max="365" step="1"')}
        <div class="muted tiny">${t("settings.pa.hint")}</div>
      </div>
      <button id="btn-save-config" class="btn primary">${t("settings.saveAlerts")}</button>
      <div id="cfg-result" class="small"></div>`;
    $("#trig-list").querySelectorAll(".t-del").forEach(b => {
      b.onclick = () => removeTrigRow(b.closest(".trig-row"));
    });
    $("#trig-list").querySelectorAll("select.t-style").forEach(sel => {
      sel.onchange = () => syncTrigPrompt(sel.closest(".trig-row"));
    });
    $("#btn-trig-add").onclick = () => {
      // 空态提示只在一条都没有时成立: 加了第一条就得撤掉(以前会一直挂在第一行上面)
      $("#trig-list .trig-empty")?.remove();
      $("#trig-list").insertAdjacentHTML("beforeend", trigRowHtml(null));
      const row = $("#trig-list").lastElementChild;
      row.querySelector(".t-del").onclick = () => removeTrigRow(row);
      row.querySelector(".t-style").onchange = () => syncTrigPrompt(row);
    };
    $("#btn-save-config").onclick = () => withBusy($("#btn-save-config"),
      () => saveConfig(["triggers", "proactivity"]), t("settings.saving"));
    restoreResult();   // 保存触发的重渲染不能把「✓ 已保存」冲掉
  },
};

/* ---------- 通知与推送(T63 从「提醒与推送」拆出): 消息怎么到达你 ----------
   触发器与打扰预算(上一页)决定"什么时候主动开口", 这里决定"开口了从哪听到" ——
   按功能作用分家, 谁也不挤谁。 */
const notifySection = {
  id: "notify", icon: "msg-plus", get title() { return t("settings.notify.sectionTitle"); },
  get desc() { return t("settings.notify.sectionDesc"); },
  needsCfg: true,   // 推送转发/服务端都要存配置: PUT 得带 /api/config 的磁盘版本
  mount(body, seq) {
    const p = CFG.push, wp = CFG.webpush || {};
    const wpOn = localStorage.getItem("echo_webpush") === "on";
    body.innerHTML = `
      <div class="cfg-block"><h3>${t("settings.notify.systemTitle")}</h3>
        <label class="frow sw-row"><span>${t("settings.notify.title")}</span>
          <input type="checkbox" class="sw" id="cfg-notify-off"></label>
        <div class="muted tiny">${t("settings.notify.hint")}</div>
        <label class="frow"><span>${t("settings.notify.browserPerm")}</span>
          <button id="btn-browser-perm" class="btn ghost tiny" ${inTauri() ? "hidden" : ""}></button></label>
        <div class="muted tiny" id="browser-perm-hint">${t("settings.notify.browserPerm.hint")}</div>
      </div>
      <div class="cfg-block"><h3>${t("settings.push.title")}</h3>
        <label class="frow"><span>${t("settings.push.provider")}</span>
          <select id="cfg-push-provider">
            ${PUSH_PROVIDERS.map(([x, key]) => `<option value="${x}" ${p.provider === x ? "selected" : ""}>${t(key)}</option>`).join("")}
          </select></label>
        <div data-push-group="ntfy" ${p.provider !== "ntfy" ? "hidden" : ""}>
          ${field(t("settings.push.ntfyUrl"), "cfg-push-ntfy_url", p.ntfy_url)}
          ${field(t("settings.push.ntfyTopic"), "cfg-push-ntfy_topic", p.ntfy_topic)}
        </div>
        <div data-push-group="bark" ${p.provider !== "bark" ? "hidden" : ""}>
          ${field(t("settings.push.barkUrl"), "cfg-push-bark_url", p.bark_url)}
          <label class="frow"><span>${t("settings.push.barkKey")}</span><input type="password" id="cfg-push-bark_key" placeholder="${p.bark_key_set ? t("settings.keySavedKeep") : t("settings.notSet")}" autocomplete="off"></label>
        </div>
        <div class="muted tiny">${t("settings.push.forwardHint")}</div>
        <div class="status-line" id="push-status-line">${t("settings.push.loading")}</div>
        <div class="pet-act-ops"><button id="btn-push-test" class="btn ghost tiny">${t("push.test")}</button></div>
      </div>
      <div class="cfg-block wide"><h3>${t("settings.wpserver.title")}</h3>
        <label class="frow"><span>${t("settings.push.webpush")}</span>
          <button id="btn-webpush" class="btn ghost tiny" ${inTauri() ? "hidden" : ""}>${wpOn ? t("push.disable") : t("push.enable")}</button>
        </label>
        <div class="muted tiny">${t("settings.push.webpushHint")}</div>
        <label class="frow sw-row" style="margin-top:10px"><span>${t("settings.wpserver.enable")}</span>
          <input type="checkbox" class="sw" id="cfg-webpush-enabled" ${wp.enabled ? "checked" : ""}></label>
        ${field(t("settings.wpserver.subject"), "cfg-webpush-subject", wp.subject || "")}
        <div class="kv"><b>${t("settings.wpserver.publicKey")}</b><span class="small" style="word-break:break-all" id="webpush-pubkey">${esc(wp.public_key || t("settings.notSet"))}</span></div>
        <div class="pet-act-ops" style="margin-top:8px">
          <button id="btn-vapid-generate" class="btn ghost tiny">${t("settings.wpserver.generate")}</button>
          <span class="muted tiny">${t("settings.wpserver.hint")}</span>
        </div>
        <div class="status-line" id="webpush-status-line">${t("settings.push.loading")}</div>
        <div class="pet-act-ops"><button id="btn-webpush-test" class="btn ghost tiny">${t("push.test")}</button></div>
      </div>
      <button id="btn-save-config" class="btn primary">${t("settings.saveNotify")}</button>
      <div id="cfg-result" class="small"></div>`;
    // 推送方式切换: 只显示对应服务商的字段(T20)
    $("#cfg-push-provider").onchange = (e) => {
      const v = e.target.value;
      document.querySelectorAll("[data-push-group]").forEach(g =>
        g.hidden = g.dataset.pushGroup !== v);
    };
    // 浏览器离线推送(T21): 订阅/注销当前浏览器
    const wpBtn = $("#btn-webpush");
    if (wpBtn) wpBtn.onclick = () => toggleWebPush(wpBtn);
    // 系统通知开关(T62): 纯本机偏好(localStorage, 与后端无关) —— 关掉后提醒照常入库,
    // 应用内横幅照常, 只是不弹系统通知(notify() 首行短路)。桌面壳与浏览器通知都走 notify()
    const nsw = $("#cfg-notify-off");
    nsw.checked = localStorage.getItem("echo_notify_off") !== "1";
    nsw.onchange = () => {
      localStorage.setItem("echo_notify_off", nsw.checked ? "0" : "1");
    };
    // 浏览器通知权限(T61 追加): requestPermission 必须发生在用户手势里才有弹窗——
    // 以前唯一的申请点在提醒到达时(push.js), 无手势的申请被浏览器静默拒绝,
    // 权限永远停在 default, 后台系统通知永远出不来。这里给一个显式按钮补上这个手势。
    const permBtn = $("#btn-browser-perm");
    const paintPerm = () => {
      if (!permBtn) return;
      let p = "default";
      try { p = typeof Notification !== "undefined" ? Notification.permission : "unsupported"; } catch { p = "unsupported"; }
      permBtn.hidden = p === "unsupported";
      permBtn.disabled = p !== "default";
      permBtn.textContent = p === "granted" ? t("settings.notify.browserPerm.granted")
        : p === "denied" ? t("settings.notify.browserPerm.denied")
        : p === "unsupported" ? t("push.noSupport")
        : t("settings.notify.browserPerm.enable");
    };
    paintPerm();
    if (permBtn) permBtn.onclick = async () => {
      try {
        const p = await Notification.requestPermission();
        paintPerm();
        toast(p === "granted" ? t("settings.notify.browserPerm.grantedToast")
          : t("settings.notify.browserPerm.deniedToast"), p === "granted" ? "ok" : "no");
      } catch (e) { toast(`✗ ${e.message}`, "no"); }
    };
    // 推送服务端(T62): 开关即点即存; subject 失焦即存(与桌宠免打扰同款);
    // 生成密钥在服务端出密钥对, 页面只拿公钥 —— 私钥永不经过浏览器
    $("#cfg-webpush-enabled").onchange = (e) => saveSwitch(e.target,
      { webpush: { enabled: e.target.checked } }, r => r.config?.webpush?.enabled);
    const subject = $("#cfg-webpush-subject");
    subject.onchange = async () => {
      const val = subject.value.trim();
      // VAPID sub 必须是 URI: 非法的值投递时才炸(单条订阅一条 warning 日志), 前端先拦一道
      if (val && !/^mailto:.+@|^https:\/\//.test(val)) {
        showResult(`✗ ${t("settings.wpserver.subjectBad")}`, false);
        return;
      }
      try {
        const r = await putConfig({ webpush: { subject: val } });
        if (r.config?.webpush?.subject !== val) throw new Error(t("settings.switch.oldBackend"));
        showResult(t("settings.savedAndApplied"), true);
      } catch (err) { showResult(`✗ ${err.message}`, false); }
    };
    $("#btn-vapid-generate").onclick = async () => {
      const btn = $("#btn-vapid-generate");
      btn.disabled = true;
      try {
        const r = await api("/push/vapid/generate", { method: "POST" }).then(x => x.json());
        if (!r.ok) { toast(`✗ ${r.error}`, "no"); return; }
        if (r.version && CFG) CFG.version = r.version;   // 生成落盘了新版本: 不更新, 下一次保存必 409
        $("#webpush-pubkey").textContent = r.public_key;
        if (!$("#cfg-webpush-enabled").checked) {   // 生成即启用: 开关跟上, 不等重渲染
          $("#cfg-webpush-enabled").checked = true;
        }
        toast(t("settings.wpserver.generated"), "ok");
      } catch (e) { toast(`✗ ${e.message}`, "no"); }
      finally { btn.disabled = false; }
    };
    $("#btn-save-config").onclick = () => withBusy($("#btn-save-config"),
      () => saveConfig(["push"]), t("settings.saving"));
    // 送达状态(T61): 打开通知区即视为已读(齿轮红点熄灭), 再拉最近投递结果逐渠道展示
    ackPushDot();
    const fillStatus = (id, rec) => {
      const el = $(id);
      if (!el) return;
      if (!rec) {
        el.className = "status-line none";
        el.textContent = t("settings.push.noRecord");
        return;
      }
      // 账本时间戳是 "YYYY-MM-DD HH:MM:SS"(空格分隔), new Date 解析前规范成 "T" 分隔
      const when = fmtRel(String(rec.at).replace(" ", "T"));
      if (rec.result === "ok") {
        el.className = "status-line ok";
        el.textContent = `✓ ${t("settings.push.lastOk")} · ${when}`;
      } else if (rec.result === "none") {
        el.className = "status-line none";
        el.textContent = t("settings.push.lastNone");
      } else {
        // 失败分三层(用户反馈: 一整块灰字一眼看不出): 主行红=出了什么事, 琥珀=该怎么办,
        // 灰色小字=原始技术错误。push.py 的 4xx 提示把出路接在原始错误后(" —— "分隔),
        // 这里按该约定拆开分别着色; 没有分隔时整段按出路展示(如"地址/key 未填全")。
        const hint = String(rec.hint || "");
        const sep = hint.indexOf(" —— ");
        const detail = sep >= 0 ? hint.slice(0, sep) : "";
        const action = sep >= 0 ? hint.slice(sep + 5) : hint;
        el.className = "status-line fail";
        el.innerHTML = `<b>✗ ${esc(t("settings.push.lastFail"))} · ${esc(when)}</b>` +
          (action ? `<span class="hint">${esc(action)}</span>` : "") +
          (detail ? `<span class="detail">${esc(detail)}</span>` : "");
      }
    };
    api("/push/status").then((r) => r.json()).then((s) => {
      fillStatus("#push-status-line", s.push);
      fillStatus("#webpush-status-line", s.webpush);
    }).catch(() => {});
    $("#btn-push-test").onclick = () => withBusy($("#btn-push-test"), async () => {
      const r = await api("/push/test",
        { method: "POST", body: JSON.stringify({ channel: "push" }) }).then((x) => x.json());
      if (r.ok) toast(t("push.testOk"), "ok");
      else toast(`✗ ${r.hint || r.error || t("push.testFail")}`, "no");
    }, t("push.testing"));
    $("#btn-webpush-test").onclick = () => withBusy($("#btn-webpush-test"), async () => {
      const r = await api("/push/test",
        { method: "POST", body: JSON.stringify({ channel: "webpush" }) }).then((x) => x.json());
      if (r.ok) toast(t("push.testOk"), "ok");
      else if (r.error) toast(`✗ ${r.error}`, "no");
      else toast(`✗ ${t("push.testFail")} (${r.sent}/${r.total})`, "no");
    }, t("push.testing"));
    restoreResult();   // 保存触发的重渲染不能把「✓ 已保存」冲掉
  },
};

/* ---------- ⑤ 桌宠 ---------- */
// 五段式图生视频提示词(T51): 唯一真相源在后端 src/echo/pet/prompts.py, 前端只缓存展示 ——
// 原先这里硬编码一份、工具里再拼一份, 迟早漂移。拉取失败则提示词区显示加载失败。
const PET_PROMPTS = {};   // act -> 提示词文本(GET /api/pet/prompts 后填充)
async function loadPetPrompts() {
  if (Object.keys(PET_PROMPTS).length) return PET_PROMPTS;
  try {
    const r = await api("/pet/prompts").then(x => x.json());
    if (r.ok && r.prompts) Object.assign(PET_PROMPTS, r.prompts);
  } catch {}
  return PET_PROMPTS;
}

// 四动作 ↔ 桌宠行为状态机: idle 必选(平时循环), wander 悠闲漫步(自动), run 跑步(跟随鼠标), click 单击互动
// 兼容: 旧素材的 walk 行在桌宠端会自动充当 wander/run(未上传新动作时)
const ACT_META = {
  idle: { label: "settings.pet.act.idle.label", short: "settings.pet.act.idle.short" },
  wander: { label: "settings.pet.act.wander.label", short: "settings.pet.act.wander.short" },
  run: { label: "settings.pet.act.run.label", short: "settings.pet.act.run.short" },
  click: { label: "settings.pet.act.click.label", short: "settings.pet.act.click.short" },
};
/* 三种桌宠模式: [模式值, 单选卡标题, 单选卡说明] —— 与下面切换结果的文案共用同一张表 */
const PET_MODES = [
  ["parametric", "settings.pet.modeShort.parametric", "settings.pet.modeHint.parametric"],
  ["builtin", "settings.pet.modeShort.builtin", "settings.pet.modeHint.builtin"],
  ["custom", "settings.pet.modeShort.custom", "settings.pet.modeHint.custom"],
];
const petModeName = (mode) => t(PET_MODES.find(([v]) => v === mode)?.[1] || PET_MODES[0][1]);
/* 大小四档(T52): 整窗缩放三处联动 */
const PET_SCALES = [[0.75, "75%"], [1, "100%"], [1.25, "125%"], [1.5, "150%"]];
const petSection = {
  id: "pet", icon: "paw", get title() { return t("pet.title"); },
  get desc() { return t("pet.desc"); },
  needsCfg: true,
  mount(body, seq) {
    const petMode = CFG.persona.pet_mode || "parametric";
    // 已生效的自制动作(从 pet_meta 读, 用于各动作状态标记)
    let appliedActs = [];
    try {
      appliedActs = (JSON.parse(CFG.persona.pet_meta || "{}").actions || []).map(a => a.name);
    } catch {}
    const applied = (act) => appliedActs.includes(act);
    // 这张卡只在参数猫模式下显示, 所以"当前"一行只可能是已启用
    const paramStatus = `<span class="tag-ok">${t("settings.pet.paramCurrent", { name: esc(petDesignName()) })}</span>`;
    const sheetStatus = petMode !== "custom" ? `<span class="muted">${t("models.notEnabled")}</span>`
      : CFG.persona.pet_sheet_id
        ? `<span class="tag-ok">${t("settings.pet.customCurrent", { acts: esc(appliedActs.join(" / ")) })}</span>`
        : `<span class="muted">${t("settings.pet.noVideo")}</span>`;
    const petActBlocks = Object.entries(ACT_META).map(([act, m]) => `
      <details class="pet-act">
        <summary>${t(m.label)}${applied(act) ? `<span class="tag-ok">${t("settings.pet.applied")}</span>` : ""}</summary>
        <div class="prompt-text" data-prompt-act="${act}">${t("settings.pet.promptLoading")}</div>
        <div class="pet-act-ops">
          <button type="button" class="btn ghost tiny pet-copy" data-act="${act}">${t("settings.pet.copyPrompt")}</button>
          <label class="btn primary tiny" style="display:inline-block">${t("settings.pet.upload", { act: t(m.short) })}
            <input type="file" class="pet-video-file" data-act="${act}"
              accept="video/mp4,video/webm,video/quicktime,.mp4,.webm,.mov,.gif" hidden>
          </label>
          <span class="small ${applied(act) ? "tag-ok" : "muted"}">${applied(act) ? t("settings.pet.applied") : t("settings.pet.notUploaded")}</span>
        </div>
        <div class="pet-video-status small" data-status="${act}"></div>
      </details>`).join("");
    const rawScale = Number(CFG.persona.pet_scale || 1);
    const customScale = !PET_SCALES.some(([v]) => v === rawScale);
    body.innerHTML = `
      <div class="cfg-block wide"><h3>${t("pet.mode")}</h3>
        <div class="choice-cards" role="radiogroup" aria-label="${esc(t("pet.mode"))}">
          ${PET_MODES.map(([v, nameKey, hintKey]) => `
            <label class="choice-card ${petMode === v ? "sel" : ""}"><input type="radio" name="pet-mode" value="${v}" ${petMode === v ? "checked" : ""}>
              <b>${t(nameKey)}</b><small>${t(hintKey)}</small></label>`).join("")}
        </div>
        <div class="muted tiny" style="margin-top:10px">${t("settings.pet.modeHint")}</div>
        ${inTauri()
          ? `<div class="pet-vis">
              <button id="btn-pet-toggle" class="btn small">${ic("paw", "sm")}<span>${t("pet.show")}</span></button>
              <span class="muted tiny">${t("pet.hideHint")}</span>
            </div>
            <label class="frow sw-row" style="margin-top:10px"><span>${t("settings.pet.follow")}</span>
              <input type="checkbox" class="sw" id="cfg-pet-follow"></label>
            <div class="muted tiny">${t("settings.pet.followHint")}</div>`
          : `<div class="muted small">${t("pet.browserOnly")}</div>`}
      </div>
      <div class="cfg-block wide" id="pet-param-card" ${petMode === "parametric" ? "" : "hidden"}>
        <h3>${t("settings.pet.paramTitle")}</h3>
        <div class="kv"><b>${t("settings.pet.current")}</b><span>${paramStatus}</span></div>
        <div class="muted tiny">${t("settings.pet.paramHint")}</div>
        <div id="pet-param-grid" class="pet-grid"></div>
        <div class="pet-act-ops" style="margin-top:8px">
          <button id="btn-pet-ai" class="btn primary tiny">${t("settings.pet.aiBtn")}</button>
          <button id="btn-pet-default" class="btn ghost tiny">${t("settings.pet.resetBtn", { name: esc(petDesignName(DEFAULT_DESIGN)) })}</button>
          <span class="muted tiny">${t("settings.pet.aiHint")}</span>
        </div>
      </div>
      <div class="cfg-block wide" id="pet-builtin-card" ${petMode === "builtin" ? "" : "hidden"}>
        <h3>${t("settings.pet.builtinTitle")}</h3>
        <div class="muted tiny">${t("settings.pet.builtinHint")}</div>
        <div id="pet-builtin-grid" class="pet-grid"><span class="muted tiny">${t("settings.loading")}</span></div>
      </div>
      <div class="cfg-block wide" id="pet-custom-card" ${petMode === "custom" ? "" : "hidden"}>
        <h3>${t("settings.pet.customTitle")}</h3>
        <div class="kv"><b>${t("settings.pet.current")}</b><span>${sheetStatus}</span></div>
        <div class="pet-steps">
          <div class="muted tiny">${t("settings.pet.step1")}</div>
          <div class="muted tiny">${t("settings.pet.step2")}</div>
          <div class="muted tiny">${t("settings.pet.step3")}</div>
        </div>
        <div class="pet-acts">${petActBlocks}</div>
        <button id="btn-sheet-reset" class="btn ghost tiny">${t("settings.pet.clearBtn")}</button>
      </div>
      <div class="cfg-block"><h3>${t("pet.size")}</h3>
        <div class="seg" id="pet-scale-seg" role="group" aria-label="${esc(t("pet.size"))}">
          ${PET_SCALES.map(([v, pct]) => `<button type="button" data-scale="${v}" aria-pressed="${rawScale === v}" class="${rawScale === v ? "active" : ""}">${pct}</button>`).join("")}
        </div>
        <div class="muted tiny">${t("pet.sizeDesc")}${customScale ? ` ${t("settings.pet.customScale", { v: esc(String(rawScale)) })}` : ""}</div>
      </div>
      <div class="cfg-block"><h3>${t("pet.dnd")}</h3>
        <div class="frow-2">
          <label class="frow col"><span>${t("pet.dndStart")}</span>
            <input id="cfg-persona-dnd_start" type="time" value="${esc(CFG.persona.dnd_start || "")}"></label>
          <label class="frow col"><span>${t("pet.dndEnd")}</span>
            <input id="cfg-persona-dnd_end" type="time" value="${esc(CFG.persona.dnd_end || "")}"></label>
        </div>
        <div class="muted tiny">${t("pet.dndHint")}</div>
      </div>
      <div id="cfg-result" class="small"></div>`;
    bindPetPage();
    restoreResult();   // 重渲染(保存触发的 config 广播)后回填刚才的反馈, 别让用户以为没点上
  },
};

/* ---------- ⑥ 连接与安全: Echo 连到哪里、谁能访问它、它能抓什么 ----------
   T56 新增分类: 这些原先散在「运行状态」里(状态页因此混着要动配置的控件);
   ingest.allow_private 则是配置里有、界面里一直没有的那一个。 */
const connSection = {
  id: "conn", icon: "link", get title() { return t("settings.conn.title"); },
  get desc() { return t("settings.conn.desc"); },
  needsCfg: true,   // 两个开关都要存配置: PUT 得带 /api/config 的磁盘版本(putConfig), 初值也从那里读
  async mount(body, seq) {
    const s = await (await api("/settings")).json();
    if (seq !== settingsSeq) return;
    /* 对外开放(T55): 开关即点即存; 后端 handler 运行时读配置 —— 改完即生效, 不用重启 */
    const mcpOn = !!CFG.mcp?.enabled;
    const mcpUrl = `${(state.backend || location.origin).replace(/\/+$/, "")}/api/mcp`;
    const mcpNote = !mcpOn ? ""
      : s.auth_required
        ? `<div class="muted tiny" style="margin-top:10px">${t("settings.mcp.authHint")}</div>`
        : `<div class="tag-warn small" style="margin-top:10px">${t("settings.mcp.noToken")}</div>`;   // 免令牌模式下非浏览器客户端也放行
    const copyBtn = mcpOn && s.auth_required && state.token
      ? ` <button class="btn ghost tiny" id="btn-mcp-copy">${t("settings.mcp.copy")}</button>` : "";
    // 本机(T62): 壳才有的能力(开机自启/检查更新)只在桌面端渲染, 浏览器整卡不出现
    const tauri = inTauri() ? window.__TAURI_INTERNALS__ : null;
    const localCard = !tauri ? "" : `
      <div class="cfg-block" id="conn-local-card"><h3>${t("settings.local.title")}</h3>
        <label class="frow sw-row"><span>${t("settings.local.autostart")}</span>
          <input type="checkbox" class="sw" id="cfg-autostart"></label>
        <div class="muted tiny">${t("settings.local.autostartHint")}</div>
        <div class="kv" style="margin-top:8px"><b>${t("settings.local.update")}</b></div>
        <div class="update-panel" data-update-panel style="margin-top:10px"></div>
        <div class="muted tiny">${t("settings.local.updateHint")}</div>
      </div>`;
    body.innerHTML = `
      ${localCard}
      <div class="cfg-block"><h3>${t("settings.conn.backend")}</h3>
        <div class="kv"><b>${t("settings.conn.address")}</b><span class="small">${esc(state.backend || location.origin)}</span></div>
        <div class="kv"><b>${t("settings.auth")}</b><span class="small">${s.auth_required ? t("settings.authBearer") : t("settings.authOff")}</span></div>
        <div class="kv"><b>${t("settings.version")}</b><span class="small">v${esc(s.version || "?")}</span></div>
        <button id="btn-change-backend" class="btn ghost small">${t("settings.changeBackend")}</button>
      </div>
      <div class="cfg-block"><h3>${t("settings.mcp.title")}</h3>
        <label class="frow sw-row"><span>${t("settings.mcp.enable")}</span>
          <input type="checkbox" class="sw" id="cfg-mcp-enabled" ${mcpOn ? "checked" : ""}></label>
        <div class="kv"><b>${t("settings.mcp.endpoint")}</b><span class="small">${
          mcpOn ? `${esc(mcpUrl)}${copyBtn}` : t("settings.mcp.off")}</span></div>
        ${mcpNote}
        <div class="muted tiny" style="margin-top:10px">${t("settings.mcp.hint")}</div>
      </div>
      <div class="cfg-block wide"><h3>${t("settings.ingest.title")}</h3>
        <label class="frow sw-row"><span>${t("settings.ingest.enable")}</span>
          <input type="checkbox" class="sw" id="cfg-ingest-allow_private" ${CFG.ingest?.allow_private ? "checked" : ""}></label>
        <div class="tag-warn small" style="margin-top:10px">${t("settings.ingest.warning")}</div>
        <div class="muted tiny" style="margin-top:8px">${t("settings.ingest.hint")}</div>
      </div>`;
    if (tauri) {
      // 开机自启(T62): 初值问壳(权威是系统注册表, 不是任何本地记忆), 切换走窄命令,
      // 壳那边会同步刷新托盘勾选态
      const asw = $("#cfg-autostart");
      tauri.invoke("autostart_get").then(on => { asw.checked = !!on; }).catch(() => {
        asw.disabled = true;
        asw.closest(".frow").title = t("settings.local.unavailable");
      });
      asw.onchange = async () => {
        asw.disabled = true;
        try {
          await tauri.invoke("autostart_set", { on: asw.checked });
        } catch (e) {
          asw.checked = !asw.checked;
          toast(`✗ ${e.message}`, "no");
        }
        asw.disabled = false;
      };
      // 更新卡片: 壳是状态机, 这里按 update-status 事件渲染(发现/下载进度/立即安装/稍后)
      mountUpdatePanel();
    }
    $("#btn-change-backend").onclick = () => openSetup();
    // 保存成功后后端会广播 config → 本页重渲染: 接入地址/令牌提示/警告跟着新状态走, 这里不用手改
    $("#cfg-mcp-enabled").onchange = (e) => saveSwitch(e.target,
      { mcp: { enabled: e.target.checked } }, r => r.config?.mcp?.enabled);
    $("#cfg-ingest-allow_private").onchange = (e) => saveSwitch(e.target,
      { ingest: { allow_private: e.target.checked } }, r => r.config?.ingest?.allow_private);
    const copy = $("#btn-mcp-copy");
    if (copy) copy.onclick = async () => {
      try {
        await navigator.clipboard.writeText(`${mcpUrl}?token=${encodeURIComponent(state.token)}`);
        copy.textContent = t("settings.mcp.copied");
        setTimeout(() => { copy.textContent = t("settings.mcp.copy"); }, 2000);
      } catch (e) { toast(`✗ ${e.message}`, "no"); }
    };
  },
};

/* 当前参数猫的名字(设置页状态行用); design 省略 = 默认那只。
   解析失败一律回落到默认设计: 名字由 param-pet.js 统一给, 这里不另写一份。 */
function petDesignName(design) {
  try { return normalizeDesign(design || JSON.parse(CFG.persona.pet_design || "{}")).name; }
  catch { return normalizeDesign(DEFAULT_DESIGN).name; }
}
/* 当前设计的归一化 JSON(判断预设选中态用) */
function currentDesignJson() {
  try { return JSON.stringify(normalizeDesign(JSON.parse(CFG.persona.pet_design || "{}"))); }
  catch { return "{}"; }
}
async function saveParamDesign(design, okMsg) {
  try {
    await putConfig({ persona: { pet_mode: "parametric", pet_design: JSON.stringify(design) } });
    showResult(okMsg, true);
    syncPresetSelection();   // 选中态跟着配置走: 恢复默认后不能还亮着上一只预设
  } catch (err) {
    showResult(`✗ ${err.message}`, false);
  }
}
/* 操作反馈。为什么需要记住: 保存会触发后端 WS config 广播 → 本页重渲染, 新渲染出的
   #cfg-result 是空的, 用户刚看到的「✓ 已切换为…」会被冲掉, 看起来像"点了没反应"。
   所以把最近一次反馈存模块级, 重渲染后回填。
   T56: 带保存按钮的人设/提醒两页也接了进来 —— 实测那里的「✓ 已保存」只活了 3ms。 */
let lastResult = null;
function showResult(text, ok, cls) {
  lastResult = { text, cls: cls || (ok ? "small tag-ok" : "small tag-no"), at: Date.now() };
  paintResult();
}
function paintResult() {
  const el = $("#cfg-result");
  if (!el || !lastResult) return;
  // 超过 12 秒的旧反馈不再回填(用户早已离开那一步操作)
  if (Date.now() - lastResult.at > 12_000) return;
  el.textContent = lastResult.text;
  el.className = lastResult.cls;
}
/* 重渲染后回填。为什么要延迟再补一次: 保存 → WS config 广播 → 重渲染,
   而广播可能晚于本次渲染到达并触发第二次重渲染, 一次性回填会被冲掉。
   用短延迟补一次, 覆盖"第二次重渲染"这个窗口。 */
function restoreResult() {
  paintResult();
  setTimeout(paintResult, 400);
  setTimeout(paintResult, 1200);
}
/* 预设选中态重算: 与当前设计完全一致的那只亮起(都不匹配就全灭, 表示"AI 捏的自定义形态") */
function syncPresetSelection() {
  const cur = currentDesignJson();
  document.querySelectorAll("#pet-param-grid .pet-card").forEach((b, i) => {
    const p = PET_PRESETS[i];
    b.classList.toggle("sel", !!p && cur === JSON.stringify(normalizeDesign(p.design)));
  });
}

/* 桌宠页交互: 模式/参数猫/内置网格/提示词复制/视频上传(全部即点即存, WS 广播热切换) */
function bindPetPage() {
  // 模式切换: 即点即存, 后端 WS 广播 → 桌宠窗口热切换
  document.querySelectorAll('input[name="pet-mode"]').forEach(r => {
    r.onchange = async () => {
      const mode = document.querySelector('input[name="pet-mode"]:checked').value;
      // 三张卡跟着模式换(标题要和内容对得上): 不在当前模式的卡不占位
      $("#pet-param-card").toggleAttribute("hidden", mode !== "parametric");
      $("#pet-builtin-card").toggleAttribute("hidden", mode !== "builtin");
      $("#pet-custom-card").toggleAttribute("hidden", mode !== "custom");
      // .sel 兜底: 不支持 :has 的引擎上选中态全靠它(与外观页语言卡同一手法)
      document.querySelectorAll("#settings-body .choice-card").forEach(c =>
        c.classList.toggle("sel", c.querySelector("input").checked));
      try {
        await putConfig({ persona: { pet_mode: mode } });
        showResult(t("settings.pet.modeSwitched", { name: petModeName(mode) }), true);
      } catch (err) {
        showResult(`✗ ${err.message}`, false);
      }
    };
  });
  // 参数猫(T51): 预设缩略图(canvas 静态一帧) + AI 捏 + 恢复默认
  (async () => {
    const grid = $("#pet-param-grid");
    if (!grid) return;
    grid.innerHTML = PET_PRESETS.map(p => `
      <button class="pet-card" data-id="${p.id}" title="${esc(p.name)}">
        <canvas width="96" height="96"></canvas><span>${esc(p.name)}</span>
      </button>`).join("");
    grid.querySelectorAll("canvas").forEach((cv, i) => drawPreview(cv, PET_PRESETS[i].design));
    syncPresetSelection();
    grid.querySelectorAll(".pet-card").forEach((b, i) => {
      b.onclick = () => saveParamDesign(PET_PRESETS[i].design,
        t("settings.pet.presetSwitched", { name: PET_PRESETS[i].name }));   // 选中态由 syncPresetSelection 统一刷
    });
    $("#btn-pet-ai").onclick = () => {
      // 把开场白填进聊天输入框: 捏猫由对话 agent 的 design_pet 工具落地(MCP 外部 AI 同款)
      const inp = $("#input") || $("#h-input");
      if (inp) { inp.value = t("settings.pet.aiSay"); inp.focus(); }
      toast(t("settings.pet.aiToast"));
    };
    $("#btn-pet-default").onclick = () => saveParamDesign(DEFAULT_DESIGN, t("settings.pet.resetDone"));
  })();
  // 内置宠物网格(pets/ 相对路径, 后端静态托管与桌面端共用同一份素材)
  (async () => {
    const grid = $("#pet-builtin-grid");
    if (!grid) return;
    try {
      const list = await (await fetch("pets/index.json")).json();
      grid.innerHTML = list.map(p => `
        <button class="pet-card ${(CFG.persona.pet_builtin || "") === p.id
          || (!CFG.persona.pet_builtin && p.id === list[0].id) ? "sel" : ""}"
          data-id="${p.id}" title="${esc(t("settings.pet.actionsTitle", { actions: p.actions.join(" / ") }))}">
          <img src="pets/${p.id}/preview.webp" alt="${esc(p.name)}"><span>${esc(p.name)}</span>
        </button>`).join("");
      grid.querySelectorAll(".pet-card").forEach(b => {
        b.onclick = async () => {
          grid.querySelectorAll(".pet-card").forEach(x => x.classList.remove("sel"));
          b.classList.add("sel");
          try {
            await putConfig({
              persona: { pet_mode: "builtin", pet_builtin: b.dataset.id } });
            showResult(t("settings.pet.builtinSelected", { name: b.querySelector("span").textContent }), true);
          } catch (err) {
            showResult(`✗ ${err.message}`, false);
          }
        };
      });
    } catch {
      grid.innerHTML = `<span class="muted tiny">${t("settings.pet.assetsMissing")}</span>`;
    }
  })();
  // 自制动态宠物: 各动作复制提示词(后端加载) / 上传视频 → 后台合并重建
  document.querySelectorAll(".pet-copy").forEach(b => {
    b.onclick = () => {
      const txt = PET_PROMPTS[b.dataset.act];
      if (!txt) { toast(t("settings.pet.promptNotReady")); return; }
      navigator.clipboard.writeText(txt);
      b.textContent = t("settings.copied");
      setTimeout(() => { b.textContent = t("settings.pet.copyPrompt"); }, 2000);
    };
  });
  // 提示词异步填充(T51: 真相源在后端 /api/pet/prompts)
  loadPetPrompts().then(() => {
    document.querySelectorAll("[data-prompt-act]").forEach(el => {
      const txt = PET_PROMPTS[el.dataset.promptAct];
      el.textContent = txt || t("settings.pet.promptLoadFailed");
    });
  });
  // 上传成功后原地更新卡片 ✓ 标记(不整块重渲染, 避免折叠卡片/丢失反馈)
  const markApplied = (act) => {
    const box = document.querySelector(`.pet-video-file[data-act="${act}"]`)?.closest(".pet-act");
    if (!box) return;
    const sum = box.querySelector("summary");
    if (sum && !sum.querySelector(".tag-ok")) {
      const tag = document.createElement("span");
      tag.className = "tag-ok";
      tag.textContent = t("settings.pet.applied");
      sum.appendChild(tag);
    }
    const row = box.querySelector(".pet-act-ops > .small");
    if (row) { row.className = "small tag-ok"; row.textContent = t("settings.pet.applied"); }
  };
  const setUploadMark = (act, ok, text) => {
    const row = document.querySelector(
      `.pet-video-file[data-act="${act}"]`)?.closest(".pet-act")?.querySelector(".pet-act-ops > .small");
    if (row) { row.className = ok ? "small tag-ok" : "small muted"; row.textContent = text; }
  };
  document.querySelectorAll(".pet-video-file").forEach(inp => {
    inp.onchange = async () => {
      const f = inp.files[0];
      if (!f) return;
      const act = inp.dataset.act;
      const status = document.querySelector(`[data-status="${act}"]`);
      const t0 = Date.now();
      const tick = setInterval(() => {
        if (status) status.innerHTML =
          `<span class="muted">${t("settings.pet.parsing", { n: Math.round((Date.now() - t0) / 1000) })}</span>`;
      }, 1000);
      setUploadMark(act, false, t("settings.pet.parsingShort"));
      if (status) status.innerHTML = `<span class="muted">${t("settings.pet.parsingStart", { name: esc(f.name) })}</span>`;
      try {
        const fd = new FormData();
        fd.append("file", f);
        fd.append("action", act);
        const r = await (await api("/pet/video", { method: "POST", body: fd })).json();
        clearInterval(tick);
        if (r.applied) {
          if (status) status.innerHTML =
            `<span class="tag-ok">${t("settings.pet.parseDone", { name: esc(f.name), acts: esc(Object.keys(r.actions).join(" / ")) })}</span>`;
          markApplied(act);
        } else {
          setUploadMark(act, false, t("settings.pet.savedPending"));
          if (status) status.innerHTML = `<span class="muted">${esc(r.message || t("settings.saved"))}</span>`;
        }
      } catch (e) {
        clearInterval(tick);
        setUploadMark(act, false, t("settings.pet.notUploaded"));
        if (status) status.innerHTML = `<span class="tag-no">${t("settings.pet.parseFailed", { msg: esc(e.message) })}</span>`;
      }
      inp.value = "";  // 允许重选同一文件
    };
  });
  $("#btn-sheet-reset").onclick = async () => {
    if (!(await confirmBox({
      title: t("settings.pet.clearTitle"),
      body: t("settings.pet.clearBody"),
      ok: t("settings.pet.clearOk"), danger: true,
    }))) return;
    await withBusy($("#btn-sheet-reset"), async () => {
      await api("/pet/video", { method: "DELETE" });  // 清原始视频+配置, WS 广播回退
      showResult(t("settings.pet.cleared"), true);
      openSettings("pet");
    }, t("settings.clearing"));
  };
  /* 大小(T52): 四档即点即存 → WS config 广播 → 桌宠窗读 pet_scale 热缩放 */
  $("#pet-scale-seg").querySelectorAll("button").forEach(b => {
    b.onclick = async () => {
      const v = Number(b.dataset.scale);
      // 选中态先落定(不等网络往返): 点哪一档就亮哪一档, 失败由下一次重渲染(或重进本页)纠回
      document.querySelectorAll("#pet-scale-seg button").forEach(x => {
        x.classList.toggle("active", x === b);
        x.setAttribute("aria-pressed", String(x === b));
      });
      try {
        await putConfig({ persona: { pet_scale: v } });
        showResult(t("settings.pet.sizeChanged", { pct: `${v * 100}` }), true);
      } catch (err) {
        showResult(`✗ ${err.message}`, false);
      }
    };
  });
  /* 免打扰时段: 跟这页其它设置一样即点即存(离开输入框就存) */
  ["cfg-persona-dnd_start", "cfg-persona-dnd_end"].forEach(id => {
    const el = $("#" + id);
    if (!el) return;
    el.onchange = async () => {
      try {
        const r = await putConfig({
          persona: { dnd_start: $("#cfg-persona-dnd_start").value.trim(),
                     dnd_end: $("#cfg-persona-dnd_end").value.trim() } });
        const res = $("#cfg-result");
        res.textContent = r.persisted ? t("settings.pet.dndSaved") : t("settings.runtimeOnlyShort");
        res.className = "small tag-ok";
      } catch (err) {
        const res = $("#cfg-result");
        res.textContent = `✗ ${err.message}`;
        res.className = "small tag-no";
      }
    };
  });

  /* 跟随鼠标(T62): 状态权威在宠物窗(它翻转时自己写 pet_follow), 设置页不双写 ——
     只转发壳广播的 pet-toggle-follow 让它自翻转, 然后重读存储同步开关显示。
     宠物窗隐藏时它的 JS 仍在跑, 事件照达; Alt+P 与悬浮条走的也是同一个事件。 */
  const followSw = $("#cfg-pet-follow");
  if (followSw) {
    followSw.checked = localStorage.getItem("pet_follow") === "1";
    followSw.onchange = async () => {
      try {
        await window.__TAURI__.event.emitTo("pet", "pet-toggle-follow");
      } catch (e) { toast(t("settings.pet.followFailed", { msg: e.message }), "no"); }
      // 两拍重读同步显示: 宠物窗翻转完就写盘, 事件慢/窗口刚唤起时第二拍自愈
      for (const ms of [300, 900])
        setTimeout(() => { followSw.checked = localStorage.getItem("pet_follow") === "1"; }, ms);
    };
  }

  /* 桌宠窗口显隐: 之前只有「显示宠物」, 点了永远传 on:true —— 开得了收不了。
     现在先问桌面壳「现在开着吗」, 按钮跟着状态走, 点一下就翻面。
     (这里不能用 await: bindPetPage 不是 async, 一个 await 就能让整个模块语法出错,
      连带整个 app 起不来 —— 语法错误不报错, 只是页面全白。)
     局部变量叫 tauri 不叫 t: 叫 t 会把 i18n 的 t() 顶掉(T53 踩过)。 */
  const petBtn = $("#btn-pet-toggle");
  if (petBtn) {
    const label = petBtn.querySelector("span");
    const paint = (on) => {
      if (label) label.textContent = on ? t("pet.hide") : t("pet.show");
      petBtn.classList.toggle("primary", on);
    };
    const tauri = window.__TAURI_INTERNALS__;
    let visible = false;
    Promise.resolve(tauri.invoke("get_pet_visible"))
      .then(v => { visible = !!v; paint(visible); })
      .catch(() => paint(false));   // 问不到就先当没开
    petBtn.onclick = async () => {
      const next = !visible;
      try {
        await tauri.invoke("set_pet_mode", { on: next });
        visible = next;
        paint(visible);
        const res = $("#cfg-result");
        res.textContent = visible ? t("settings.pet.windowShown") : t("settings.pet.windowHidden");
        res.className = "small tag-ok";
      } catch (e) { toast(t("settings.pet.toggleFailed", { msg: e.message }), "no"); }
    };
  }
}

/* 分类顺序即导航顺序: 前六项是「设置」(group 缺省 = settings), 末尾的「运行状态」归「关于」——
   它只陈述事实, 不该混在要动配置的分类中间(T56)。 */
const SECTIONS = [
  uiSection, modelSection, personaSection, alertsSection, notifySection, petSection, connSection,
  statusSection,
];
const GROUP_KEYS = { settings: "settings.nav.groupSettings", about: "settings.nav.groupAbout" };

/* 后端连不上时的统一失败卡: 各分类的 mount 在失败前已经渲染了各自的结构, 留半成品
   且尺寸不一(模型页几乎全高/人设页矮); 这里统一换成一张卡, 并把**不依赖后端的
   壳能力**(更新卡片、连接入口)收进来 —— 更新与开机自启是本机能力, 不该被后端配置拖下水。 */
function showBackendDown(el, err) {
  const tauri = inTauri() ? window.__TAURI_INTERNALS__ : null;
  el.innerHTML = `<div class="cfg-block wide" style="max-width:720px">
    <h3>${t("settings.offline.title")}</h3>
    <div class="offline-body">
      <div class="offline-msg"><span class="offline-dot"></span><span>${
        t("dom.disconnected", { msg: esc(err?.message || t("err.requestFailed")) })}</span></div>
      <div class="update-actions">
        ${tauri ? `<button class="btn primary small" id="offline-connect">${t("settings.offline.connect")}</button>` : ""}
        <button class="btn ghost small" id="offline-retry">${t("settings.offline.retry")}</button>
      </div>
    </div>
    ${tauri ? `<div class="offline-update">
      <div class="upd-label">${t("settings.update.section")}</div>
      <div class="update-panel" data-update-panel></div>
    </div>
    <div class="muted tiny" style="margin-top:10px">${t("settings.offline.updateHint")}</div>` : ""}
  </div>`;
  $("#offline-retry").onclick = () => openSettings(activeCat);
  $("#offline-connect")?.addEventListener("click", () => openSetup());
  if (tauri) mountUpdatePanel();
}

/* 配置在别处被改了(聊天里 AI 捏猫 / 手机端改设置): push.js 收到 WS config 广播后派发该事件。
   设置页正开着就重渲染当前分类 —— 否则「当前形象」和预设选中态停在旧值, 用户以为改动没生效。
   事件解耦避免 settings ↔ push 循环 import。 */
window.addEventListener("echo:config-changed", () => {
  const page = document.getElementById("view-settings");
  if (!page || page.hidden) return;
  const active = document.querySelector("#settings-cats .scat.active")?.dataset.cat;
  if (!active) return;
  // 留住用户当前滚动位置: 保存(如点大小档位)本身就触发这条链, 跳回页首等于"页面乱跳"
  const main = document.getElementById("settings-main");
  openSettings(active, { keepScroll: true, scrollTop: main ? main.scrollTop : 0 }).catch(() => {});
});

/* 语言切换(T53): 设置页正开着就原地重渲染当前分类(保留滚动); 其它视图各自订阅。 */
onLangChange(() => {
  const page = document.getElementById("view-settings");
  if (!page || page.hidden) return;
  const active = document.querySelector("#settings-cats .scat.active")?.dataset.cat;
  if (!active) return;
  const main = document.getElementById("settings-main");
  openSettings(active, { keepScroll: true, scrollTop: main ? main.scrollTop : 0 }).catch(() => {});
});

/* 导航列页脚: 版本号。/api/settings 只取一次, 后面复用 */
let VERSION = "";
async function ensureVersion() {
  if (VERSION) return VERSION;
  try {
    const s = await (await api("/settings")).json();
    VERSION = s.version || "";
  } catch { VERSION = ""; }
  const foot = $("#set-foot");
  if (foot) foot.textContent = VERSION ? `v${VERSION}` : "";
  return VERSION;
}

/* ---------- 入口: 打开整页设置并落到指定分类 ----------
   opts.keepScroll + opts.scrollTop: "外部配置变更"重渲染时保留滚动位置(见事件监听处) */
export async function openSettings(cat, opts = {}) {
  const seq = ++settingsSeq;
  if (SECTIONS.some(s => s.id === cat)) {
    if (cat !== activeCat) lastResult = null;   // 换分类不带着上一页的操作反馈
    activeCat = cat;
  }
  const sec = SECTIONS.find(s => s.id === activeCat);
  ensureVersion();
  // 左侧分类导航
  const nav = $("#settings-cats");
  let lastGroup = null;
  nav.innerHTML = SECTIONS.map(s => {
    const g = s.group || "settings";
    // 分组标题只出现在每组第一项前面: 分组是结构信息(设置 / 关于), 不是装饰
    const head = g === lastGroup ? "" : `<div class="scat-group" aria-hidden="true">${esc(t(GROUP_KEYS[g]))}</div>`;
    lastGroup = g;
    // T61 两级红点: 通知分类带引导点(送达失败未读时亮, 打开该分类即已读)
    const dot = s.id === "notify" ? `<span class="tab-dot" id="notify-dot" hidden></span>` : "";
    return `${head}<button class="scat ${s.id === activeCat ? "active" : ""}" data-cat="${s.id}"
      role="tab" aria-selected="${s.id === activeCat}">${ic(s.icon, "sm")}<span>${s.title}</span>${dot}</button>`;
  }).join("");
  nav.querySelectorAll(".scat").forEach(b => { b.onclick = () => openSettings(b.dataset.cat); });
  refreshPushDot();   // 导航列刚(重)建, 分类红点元素在: 按账本刷新(打开任何分类都能看到引导)
  $("#settings-title").textContent = sec.title;
  $("#settings-desc").textContent = sec.desc || "";
  // 模型页是“铺满可用高度的面板”(左导航/右详情各自滚动); 其它分类照旧整页滚动
  $("#settings-main").classList.toggle("fill", !!sec.fill);
  const body = $("#settings-body");
  showSkeleton(body, 4);
  try {
    if (sec.needsCfg) {
      // 每次进页都重取: 保存/上传后的新值要如实展示
      const c = ++cfgSeq;
      CFG = await (await api("/config")).json();
      if (c !== cfgSeq || seq !== settingsSeq) return;
    }
    await sec.mount(body, seq);
    // 换分类回到页首, 别停在上一分类的滚动位置; 但"外部配置变更"触发的重渲染
    // (echo:config-changed, 如聊天里 AI 捏猫/改大小)要留住用户当前的滚动位置 ——
    // 用户刚在页面中下部点完大小档位, 跳回顶部看起来就像"点了没反应页面还乱跳"
    $("#settings-main").scrollTop = opts.keepScroll ? (opts.scrollTop || 0) : 0;
  } catch (e) {
    // 骨架可能被各分类 mount 的半成品容器覆盖(showLoadError 只在有骨架时替换),
    // 统一渲染「后端未连接」卡, 并保留不依赖后端的更新/连接入口
    if (seq === settingsSeq) showBackendDown(body, e);
    console.error(e);
  }
}

/* 所有配置保存都从这里走.
   两个坑: (1) 后端有乐观并发, PUT 必须带上加载时的磁盘版本, 漏了就 409;
   (2) 存成功后版本号就变了, 不更新的话同一页第二次保存会拿旧版本号,
   被后端判成"被别人改过" —— 用户白挨一句"请重新进入本页"。 */
async function putConfig(patch) {
  const body = { ...patch };
  if (CFG?.version) body.version = CFG.version;
  const r = await (await api("/config", { method: "PUT", body: JSON.stringify(body) })).json();
  if (r.version && CFG) CFG.version = r.version;
  return r;
}

/* 即点即存的开关(对外开放 / 链接抓取共用)。applied(r) 从回执里读出"后端实际认下的值"。
   认回执不认状态码: 旧后端不认识的分区会被 apply_edit 静默忽略并回 200(T52 教训里的
   「假成功」)—— 只看 200 就当存上了, 用户看到已开其实没开。 */
async function saveSwitch(sw, patch, applied) {
  const on = sw.checked;
  sw.disabled = true;   // 在途期间不接第二次点击: 连点两下, 第二下会拿旧版本号撞 409
  try {
    const r = await putConfig(patch);
    if (applied(r) !== on) throw new Error(t("settings.switch.oldBackend"));
    if (r.persisted === false) toast(t("settings.runtimeOnly"), "no");
  } catch (err) {
    sw.checked = !on;   // 没存上就把开关弹回去
    toast(`✗ ${err.message}`, "no");
  } finally {
    sw.disabled = false;
  }
}

/* ---------- 保存: 只收集当前分类渲染出的分区 ---------- */
async function saveConfig(parts) {
  const v = (id) => $("#" + id)?.value?.trim() ?? "";
  const on = (id) => $("#" + id)?.checked ?? false;
  // 数值字段用 NaN 判定: `parseFloat(x) || 默认值` 会把用户故意填的 0 吞回默认
  // (due_ahead_min=0 想关预提醒、冷却=0 都会被静默改掉)
  const num = (id, def) => {
    const x = parseFloat(v(id));
    return Number.isFinite(x) ? x : def;
  };
  const int = (id, def) => {
    const x = parseInt(v(id), 10);
    return Number.isFinite(x) ? x : def;
  };
  const body = {};
  for (const part of parts) {
    if (part === "persona") {
      const persona = {};
      const styleEl = $("#cfg-persona-style");   // 节点不在就整个不发该字段, 别拿 undefined 覆盖人设
      if (styleEl) persona.style = styleEl.value;
      // 免打扰时段搬去桌宠页了(那边即点即存): 这里没有这两个节点,
      // 发了空串就等于把用户设的时段悄悄清掉 —— 只在节点确实存在时才带
      const dndStart = $("#cfg-persona-dnd_start"), dndEnd = $("#cfg-persona-dnd_end");
      if (dndStart || dndEnd) {
        persona.dnd_start = dndStart?.value.trim() ?? "";
        persona.dnd_end = dndEnd?.value.trim() ?? "";
      }
      body.persona = persona;
    } else if (part === "memory") {
      body.memory = {
        backend: v("cfg-memory-backend") || "local",
        auto_extract: on("cfg-memory-auto_extract"),
        // 夹回量程(与 numField 的 min/max 一致): 手打能绕过 HTML 校验
        retrieval_k: Math.min(20, Math.max(1, int("cfg-memory-retrieval_k", 6))),
        max_candidates: Math.min(20, Math.max(1, int("cfg-memory-max_candidates", 6))),
        vector_threshold: Math.min(1, Math.max(0, num("cfg-memory-vector_threshold", 0.3))),
        summarize_after: Math.max(0, int("cfg-memory-summarize_after", 40)),
        query_rewrite: on("cfg-memory-query_rewrite"),
      };
    } else if (part === "triggers") {
      body.triggers = [...document.querySelectorAll(".trig-row")].map(r => {
        const style = r.querySelector(".t-style").value;
        const promptEl = r.nextElementSibling?.classList.contains("trig-prompt")
          ? r.nextElementSibling.querySelector(".t-prompt") : null;
        return {
          name: r.querySelector(".t-name").value.trim() || t("settings.trig.unnamed"),
          type: "daily",
          time: r.querySelector(".t-time").value.trim() || "08:30",
          style,
          prompt: (style === "custom" && promptEl) ? promptEl.value.trim() : "",
          enabled: r.querySelector(".t-on").checked,
        };
      });
    } else if (part === "push") {
      body.push = { provider: v("cfg-push-provider"), ntfy_url: v("cfg-push-ntfy_url"),
        ntfy_topic: v("cfg-push-ntfy_topic"), bark_url: v("cfg-push-bark_url"),
        ...(v("cfg-push-bark_key") ? { bark_key: v("cfg-push-bark_key") } : {}) };
    } else if (part === "proactivity") {
      // 提交前夹回量程(与 numField 的 min/max 一致): 手打能绕过 HTML 校验
      body.proactivity = {
        level: Math.min(5, Math.max(0, int("cfg-proactivity-level", CFG?.proactivity?.level ?? 4))),
        p2_cooldown_hours: Math.min(72, Math.max(0, num("cfg-proactivity-p2_cooldown_hours", 4))),
        due_ahead_min: Math.min(1440, Math.max(0, num("cfg-proactivity-due_ahead_min", 30))),
        stale_days: Math.min(365, Math.max(0, num("cfg-proactivity-stale_days", 0))),
      };
    }
    // 对话参数与看图模型(T63)归「模型 → 通用设置」: 它们是模型调用行为, 不是人设
  }
  try {
    const r = await putConfig(body);
    // 后端写不回文件(如 compose 里 config.yaml 挂成只读)时不能谎报已保存。
    // 走 showResult 而不是直接写节点: 保存成功本身会触发重渲染, 直接写的内容活不过这一次重渲染
    showResult(!r.ok ? t("settings.saveFailed")
      : r.persisted === false ? t("settings.runtimeOnly")
      : t("settings.savedAndApplied"), r.ok && r.persisted !== false);
  } catch (e) {
    const msg = String(e.message);
    if (msg.includes("409")) {
      // 别的窗口(桌面壳/浏览器另一页)刚保存过: 本页表单已是旧值, 不能再盖一遍
      showResult(t("settings.changedElsewhere"), false, "small tag-warn");
      return;
    }
    showResult(`✗ ${e.message}`, false);
  }
}
