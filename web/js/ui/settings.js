/* 设置(整页视图): 左侧分类导航 + 右侧内容区, 一次只渲染一个分类。
   每个分类独立保存 —— 后端 PUT /api/config 的 apply_edit 按分区做字段级合并
   ({**cur.model_dump(), **data}), 未提交的字段保留原值, 分页保存互不覆盖。 */
import { api } from "../api.js";
import { $, confirmBox, esc, showLoadError, showSkeleton, toast, withBusy } from "../dom.js";
import { ic } from "../icons.js";
import { FONT_SIZES, currentFs, setFontScale } from "../typography.js";
import { currentTheme, setTheme } from "../theme.js";
import { state, inTauri } from "../store.js";
import { toggleWebPush } from "../push.js";
import { openSetup } from "./setup.js";
import { modelSection } from "./models.js";
import { DEFAULT_DESIGN, PET_PRESETS, drawPreview, normalizeDesign } from "../../param-pet.js";
import { LANG_NATIVE_NAMES, SUPPORTED_LANGS, getLang, onLangChange, setLang, t } from "../i18n.js";

let CFG = null;  // 最近一次 GET /api/config
let settingsSeq = 0;   // 切分类/发请求的竞态守卫: 晚到的旧响应不能把旧数据盖回新分类页
let cfgSeq = 0;        // /config 请求自己的竞态守卫(旧配置不得覆盖新分类页)
let activeCat = "status";
let petVisBound = false;   // 桌宠显隐事件监听只挂一次(页面重渲染不重复绑)

function field(label, id, value) {
  return `<label class="frow"><span>${label}</span><input id="${id}" value="${esc(value ?? "")}" autocomplete="off"></label>`;
}

/* ---------- ① 运行状态 ---------- */
/* 记忆的四种类型: 后端 kind → 人话 */
const KIND_LABEL = [["profile", "settings.memKind.profile"], ["fact", "settings.memKind.fact"],
                    ["episode", "settings.memKind.episode"], ["intention", "settings.memKind.intention"]];

const statusSection = {
  id: "status", icon: "robot", get title() { return t("settings.status.title"); },
  get desc() { return t("settings.status.desc"); },
  needsCfg: true,   // MCP 开关要存配置: PUT 得带 /api/config 的磁盘版本(putConfig), 开关初值也从那里读
  async mount(body, seq) {
    const s = await (await api("/settings")).json();
    if (seq !== settingsSeq) return;
    const llm = s.llm.configured ? `<span class="tag-ok">✓ ${esc(s.llm.model)}</span>` : `<span class="tag-no">${t("settings.notConfigured")}</span>`;
    const usage = s.usage ? `<div class="kv"><b>${t("settings.usage")}</b><span>${t("settings.usageLine", { calls: s.usage.calls, tokens: s.usage.completion_tokens || 0 })}</span></div>` : "";
    /* 对外开放(T55): 开关即点即存; 后端 handler 运行时读配置 —— 改完即生效, 不用重启 */
    const mcpOn = !!CFG.mcp?.enabled;
    const mcpUrl = `${(state.backend || location.origin).replace(/\/+$/, "")}/api/mcp`;
    const mcpNote = !mcpOn ? ""
      : s.auth_required
        ? `<div class="muted tiny" style="margin-top:10px">${t("settings.mcp.authHint")}</div>`
        : `<div class="tag-warn small" style="margin-top:10px">${t("settings.mcp.noToken")}</div>`;   // 免令牌模式下非浏览器客户端也放行
    const copyBtn = mcpOn && s.auth_required && state.token
      ? ` <button class="btn ghost tiny" id="btn-mcp-copy">${t("settings.mcp.copy")}</button>` : "";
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
        <div class="kv"><b>${t("settings.modelVision")}</b><span>${s.llm.vision ? `<span class="tag-ok">✓ ${esc(s.llm.vision)}</span>` : `<span class="tag-warn">${t("settings.modelVisionOff")}</span>`}</span></div>
        <div class="kv"><b>${t("models.embedding")}</b><span>${s.embedding.enabled ? `<span class="tag-ok">✓ ${esc(s.embedding.model || "on")}</span>` : `<span class="tag-warn">${t("settings.recallKeyword")}</span>`}</span></div>
        <div class="kv"><b>${t("settings.triggers")}</b><span>${s.triggers_enabled.length ? esc(s.triggers_enabled.join(", ")) : t("models.notEnabled")}</span></div>
      </div>
      <div class="cfg-block">
        <h3>${t("settings.data.title")}</h3>
        ${usage}
        <div class="kv"><b>${t("settings.backend")}</b><span class="small">${esc(state.backend || location.origin)}</span></div>
        <div class="kv"><b>${t("settings.version")}</b><span class="small">v${esc(s.version || "?")}</span></div>
        <div class="kv"><b>${t("settings.auth")}</b><span class="small">${s.auth_required ? t("settings.authBearer") : t("settings.authOff")}</span></div>
        <button id="btn-change-backend" class="btn ghost small">${t("settings.changeBackend")}</button>
      </div>
      <div class="cfg-block wide"><h3>${t("settings.mcp.title")}</h3>
        <label class="frow"><span>${t("settings.mcp.enable")}</span>
          <input type="checkbox" id="cfg-mcp-enabled" ${mcpOn ? "checked" : ""}></label>
        <div class="kv"><b>${t("settings.mcp.endpoint")}</b><span class="small">${
          mcpOn ? `${esc(mcpUrl)}${copyBtn}` : t("settings.mcp.off")}</span></div>
        ${mcpNote}
        <div class="muted tiny" style="margin-top:10px">${t("settings.mcp.hint")}</div>
      </div>
      <div class="cfg-block wide"><h3>${t("settings.memoryComposition")}</h3>
        <div class="kind-row">${KIND_LABEL.map(([k, key]) => `
          <div class="kind"><b>${s.memory_kinds?.[k] ?? 0}</b><span>${t(key)}</span></div>`).join("")}</div>
        <div class="muted tiny" style="margin-top:10px">${t("settings.memoryCompositionHint")}</div>
      </div>`;
    $("#btn-change-backend").onclick = () => openSetup();
    // 保存成功后后端会广播 config → 本页重渲染: 接入地址/令牌提示/警告跟着新状态走, 这里不用手改
    const sw = $("#cfg-mcp-enabled");
    sw.onchange = async () => {
      const on = sw.checked;
      sw.disabled = true;   // 在途期间不接第二次点击: 连点两下, 第二下会拿旧版本号撞 409
      try {
        const r = await putConfig({ mcp: { enabled: on } });
        // 旧后端不认识 mcp 分区会静默忽略并回 200(T52 教训里的「假成功」): 认回执, 不认状态码
        if (r.config?.mcp?.enabled !== on) throw new Error(t("settings.mcp.oldBackend"));
        if (r.persisted === false) toast(t("settings.mcp.runtimeOnly"), "no");
      } catch (err) {
        sw.checked = !on;   // 没存上就把开关弹回去
        toast(`✗ ${err.message}`, "no");
      } finally {
        sw.disabled = false;
      }
    };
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

/* ---------- ② 外观(本机) ---------- */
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

/* ---------- ③ 模型 ---------- 见 ui/models.js(供应商档案 + 模型切换) ---------- */

/* ---------- ④ 人设与记忆 ---------- */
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
      <div class="cfg-block wide"><h3>人设提示词</h3>
        <label class="frow col"><span>写给 Echo 的话 —— 它每次回答前都会读一遍</span><textarea id="cfg-persona-style" rows="6">${esc(CFG.persona.style)}</textarea></label>
        <div class="muted tiny">写清楚它是谁、怎么说话、什么时候该主动开口。</div>
      </div>
      <div class="cfg-block wide"><h3>记忆与检索</h3>
        <label class="frow"><span>记忆引擎</span>
          <select id="cfg-memory-backend">
            <option value="local" ${m.backend !== "mem0" ? "selected" : ""}>本地引擎(SQLite + 全文检索)</option>
            <option value="mem0" ${m.backend === "mem0" ? "selected" : ""}>mem0 语义大脑</option>
          </select></label>
        <label class="frow"><span>自动抽取记忆</span><input type="checkbox" id="cfg-memory-auto_extract" ${m.auto_extract ? "checked" : ""}></label>
        <div class="frow-2">
          ${numField("每次检索取几条", "cfg-memory-retrieval_k", m.retrieval_k ?? 6, 'min="1" max="20"')}
          ${numField("候选上限", "cfg-memory-max_candidates", m.max_candidates ?? 6, 'min="1" max="20"')}
          ${numField("向量命中线", "cfg-memory-vector_threshold", m.vector_threshold ?? 0.3, 'step="0.05" min="0" max="1"')}
          ${numField("会话压缩阈值(条)", "cfg-memory-summarize_after", m.summarize_after ?? 40, 'min="0"')}
        </div>
        <label class="frow"><span>搜不到时改写补搜</span><input type="checkbox" id="cfg-memory-query_rewrite" ${m.query_rewrite ? "checked" : ""}></label>
        <div class="muted tiny">向量检索用的模型在「模型 → 向量检索」里配; 换记忆引擎要重启后端才生效。</div>
      </div>
      <button id="btn-save-config" class="btn primary">保存人设与记忆配置</button>
      <div id="cfg-result" class="small"></div>`;
    $("#btn-save-config").onclick = () => withBusy($("#btn-save-config"), () => saveConfig(["persona", "memory"]), "保存中…");
  },
};

/* ---------- ⑤ 提醒与推送 ---------- */
/* 自定义触发器: style=custom 时在行下提供 prompt 编辑(T20) */
function trigPromptRow(prompt) {
  const div = document.createElement("div");
  div.className = "trig-prompt";
  div.innerHTML = `<textarea rows="2" class="t-prompt" placeholder="触发时给模型的指令(自定义触发器必填)">${esc(prompt || "")}</textarea>`;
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
}
const PA_LEVELS = [
  ["0", "0 · 纯被动(消息只进「Echo 提醒」, 不弹不推)"],
  ["2", "2 · 仅到期提醒(P0)"],
  ["3", "3 · 到期提醒 + 早报晚报(P1)"],
  ["4", "4 · 全开, 主动唠叨每日≤1条(P2)"],
  ["5", "5 · 全开, 主动唠叨每日≤2条(P2 放宽)"],
];
const alertsSection = {
  id: "alerts", icon: "flame", get title() { return t("settings.alerts.title"); },
  get desc() { return t("settings.alerts.desc"); },
  needsCfg: true,
  mount(body, seq) {
    const trigRows = (CFG.triggers || []).map((tr, i) => `
      <div class="trig-row" data-i="${i}">
        <input class="t-name" value="${esc(tr.name)}" placeholder="名称">
        <input class="t-time" value="${esc(tr.time)}" placeholder="08:30">
        <select class="t-style">
          ${["morning_brief", "daily_plan", "evening_review", "memory_reflection", "custom"].map(s =>
            `<option value="${s}" ${tr.style === s ? "selected" : ""}>${s}</option>`).join("")}
        </select>
        <label class="small"><input type="checkbox" class="t-on" ${tr.enabled ? "checked" : ""}>启用</label>
        <button class="btn ghost t-del" title="删除">${ic("x", "sm")}</button>
      </div>
      ${tr.style === "custom" ? trigPromptRow(tr.prompt) : ""}`).join("");
    const p = CFG.push, pa = CFG.proactivity || {};
    body.innerHTML = `
      <div class="cfg-block wide"><h3>主动触发器</h3>
        <div id="trig-list">${trigRows || `<div class="muted small">还没有触发器。加一个, 每天固定时刻让 Echo 主动开口 —— 早安简报、晚间复盘, 或者你自己的那句提醒。</div>`}</div>
        <button id="btn-trig-add" class="btn ghost small">＋ 添加触发器</button>
      </div>
      <div class="cfg-block"><h3>主动性 (打扰预算)</h3>
        <label class="frow"><span>主动性等级</span>
          <select id="cfg-proactivity-level">
            ${PA_LEVELS.map(([v, label]) => `<option value="${v}" ${String(pa.level ?? 4) === v ? "selected" : ""}>${label}</option>`).join("")}
          </select></label>
        ${field("P2 冷却(小时)", "cfg-proactivity-p2_cooldown_hours", pa.p2_cooldown_hours ?? 4)}
        ${field("到期提前提醒(分钟)", "cfg-proactivity-due_ahead_min", pa.due_ahead_min ?? 30)}
        ${field("久违话题阈值(天, 0=关)", "cfg-proactivity-stale_days", pa.stale_days ?? 14)}
        <div class="muted tiny">等级只决定是否弹通知/推送; 0 = 完全被动, 一行配置回到安静模式</div>
      </div>
      <div class="cfg-block"><h3>推送转发 (可选, 主通道为客户端直连)</h3>
        <label class="frow"><span>方式</span>
          <select id="cfg-push-provider">
            ${["none", "ntfy", "bark"].map(x => `<option value="${x}" ${p.provider === x ? "selected" : ""}>${x}</option>`).join("")}
          </select></label>
        <div data-push-group="ntfy" ${p.provider !== "ntfy" ? "hidden" : ""}>
          ${field("ntfy 地址", "cfg-push-ntfy_url", p.ntfy_url)}
          ${field("ntfy topic", "cfg-push-ntfy_topic", p.ntfy_topic)}
        </div>
        <div data-push-group="bark" ${p.provider !== "bark" ? "hidden" : ""}>
          ${field("bark 地址", "cfg-push-bark_url", p.bark_url)}
          <label class="frow"><span>bark key</span><input type="password" id="cfg-push-bark_key" placeholder="${p.bark_key_set ? "已配置, 留空不修改" : "未配置"}" autocomplete="off"></label>
        </div>
        <label class="frow"><span>浏览器离线推送</span>
          <button id="btn-webpush" class="btn ghost tiny" ${inTauri() ? "hidden" : ""}>${localStorage.getItem("echo_webpush") === "on" ? "已启用 · 点击关闭" : "未启用 · 点击开启"}</button>
        </label>
        <div class="muted tiny">在本浏览器注册订阅; 浏览器全关时经系统通知兜底送达(需服务端 config.webpush.enabled + VAPID 密钥, 并安装可选依赖 pywebpush)</div>
      </div>
      <button id="btn-save-config" class="btn primary">保存提醒配置</button>
      <div id="cfg-result" class="small"></div>`;
    $("#trig-list").querySelectorAll(".t-del").forEach(b => {
      b.onclick = () => removeTrigRow(b.closest(".trig-row"));
    });
    $("#trig-list").querySelectorAll("select.t-style").forEach(sel => {
      sel.onchange = () => syncTrigPrompt(sel.closest(".trig-row"));
    });
    $("#btn-trig-add").onclick = () => {
      const div = document.createElement("div");
      div.className = "trig-row";
      div.innerHTML = `<input class="t-name" placeholder="名称"><input class="t-time" value="08:30">
        <select class="t-style">${["morning_brief", "daily_plan", "evening_review", "custom"].map(s => `<option>${s}</option>`).join("")}</select>
        <label class="small"><input type="checkbox" class="t-on" checked>启用</label>
        <button class="btn ghost t-del" title="删除这条提醒">${ic("x", "sm")}</button>`;
      div.querySelector(".t-del").onclick = () => removeTrigRow(div);
      div.querySelector(".t-style").onchange = () => syncTrigPrompt(div);
      $("#trig-list").appendChild(div);
    };
    // 推送方式切换: 只显示对应服务商的字段(T20)
    $("#cfg-push-provider").onchange = (e) => {
      const v = e.target.value;
      document.querySelectorAll("[data-push-group]").forEach(g =>
        g.hidden = g.dataset.pushGroup !== v);
    };
    // 浏览器离线推送(T21): 订阅/注销当前浏览器
    const wpBtn = $("#btn-webpush");
    if (wpBtn) wpBtn.onclick = () => toggleWebPush(wpBtn);
    $("#btn-save-config").onclick = () => withBusy($("#btn-save-config"),
      () => saveConfig(["triggers", "push", "proactivity"]), "保存中…");
  },
};

/* ---------- ⑥ 桌宠 ---------- */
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
  idle: { label: "① 待机(必选 · 平时循环播放)", short: "待机" },
  wander: { label: "② 悠闲漫步(可选 · 每隔一会儿自己遛达)", short: "漫步" },
  run: { label: "③ 跑步(可选 · 开「跟随鼠标」时朝鼠标跑)", short: "跑步" },
  click: { label: "④ 互动(可选 · 单击宠物时播放)", short: "互动" },
};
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
    const paramStatus = petMode !== "parametric" ? `<span class="muted">未启用</span>`
      : `<span class="tag-ok">✓ 参数猫(${esc(petDesignName())})</span>`;
    const sheetStatus = petMode !== "custom" ? `<span class="muted">未启用</span>`
      : CFG.persona.pet_sheet_id
        ? `<span class="tag-ok">✓ 动态形象(${appliedActs.join(" / ")})</span>`
        : `<span class="muted">未上传视频</span>`;
    const petActBlocks = Object.entries(ACT_META).map(([act, m]) => `
      <details class="pet-act">
        <summary>${m.label}${appliedActs.includes(act) ? '<span class="tag-ok">✓ 已生效</span>' : ""}</summary>
        <div class="prompt-text" data-prompt-act="${act}">提示词加载中…</div>
        <div class="pet-act-ops">
          <button class="btn ghost tiny pet-copy" data-act="${act}">复制提示词</button>
          <label class="btn primary tiny" style="display:inline-block">上传${m.short}视频
            <input type="file" class="pet-video-file" data-act="${act}"
              accept="video/mp4,video/webm,video/quicktime,.mp4,.webm,.mov,.gif" hidden>
          </label>
          <span class="small ${appliedActs.includes(act) ? "tag-ok" : "muted"}">${appliedActs.includes(act) ? "✓ 已生效" : "未上传"}</span>
        </div>
        <div class="pet-video-status small" data-status="${act}"></div>
      </details>`).join("");
    body.innerHTML = `
      <div class="cfg-block wide"><h3>桌宠模式</h3>
        <div class="pet-mode-row">
          <label class="small"><input type="radio" name="pet-mode" value="parametric" ${petMode === "parametric" ? "checked" : ""}>参数猫(AI 可捏 · 默认)</label>
          <label class="small"><input type="radio" name="pet-mode" value="builtin" ${petMode === "builtin" ? "checked" : ""}>内置素材(像素宠物)</label>
          <label class="small"><input type="radio" name="pet-mode" value="custom" ${petMode === "custom" ? "checked" : ""}>我的专属(视频生成)</label>
        </div>
        <div class="muted tiny">三选一, 即点即切; 后两条路线的形象互不影响, 切回来还在。</div>
        ${inTauri()
          ? `<div class="pet-vis">
              <button id="btn-pet-toggle" class="btn small">${ic("paw", "sm")}<span>显示宠物</span></button>
              <span class="muted tiny">收起只是关掉那个小窗口, 形象和设置都留着</span>
            </div>`
          : `<div class="muted small">桌宠窗口在桌面应用里才有; 浏览器打开只能配好形象, 桌宠要在桌面端唤出。</div>`}
      </div>
      <div class="cfg-block wide" id="pet-param-card" ${petMode === "parametric" ? "" : "hidden"}>
        <h3>参数猫</h3>
        <div class="kv"><b>当前</b><span>${paramStatus}</span></div>
        <div class="muted tiny">一只猫 = 一份参数, 形象与动作全代码驱动(canvas 程序化生成, 无素材文件); 点预设即用, 或让 AI 按描述捏。</div>
        <div id="pet-param-grid" class="pet-grid"></div>
        <div class="pet-act-ops" style="margin-top:8px">
          <button id="btn-pet-ai" class="btn primary tiny">让 AI 帮我捏一只…</button>
          <button id="btn-pet-default" class="btn ghost tiny">恢复默认小黑</button>
          <span class="muted tiny">聊天里直接说「把猫换成大橘色」也行</span>
        </div>
      </div>
      <div class="cfg-block" id="pet-builtin-card" ${petMode === "builtin" ? "" : "hidden"}>
        <h3>内置素材</h3>
        <div class="muted tiny">点一只即用(待机 / 走 / 跑 / 互动动画); 桌宠窗口悬停形象可开「跟随鼠标」。</div>
        <div id="pet-builtin-grid" class="pet-grid"><span class="muted tiny">加载中…</span></div>
      </div>
      <div class="cfg-block wide" id="pet-custom-card" ${petMode === "custom" ? "" : "hidden"}>
        <h3>我的专属(视频生成)</h3>
        <div class="kv"><b>当前</b><span>${sheetStatus}</span></div>
        <div class="pet-steps">
          <div class="muted tiny">第 1 步: 准备一张清晰的宠物照片(正面全身、光线充足最佳)</div>
          <div class="muted tiny">第 2 步: 复制各动作的提示词, 和「同一张照片」一起交给图生视频平台(豆包/即梦/可灵, 开「角色一致性」), 分别生成 2-4 秒纯白背景视频; 动作幅度小、画面稳定最重要, 镜头一动就废</div>
          <div class="muted tiny">第 3 步: 把生成的视频按动作分别上传 — 后台自动抽帧抠图、跨动作对齐合并成一套动画, 上传即生效(桌宠热切换)</div>
        </div>
        <div class="pet-acts">${petActBlocks}</div>
        <button id="btn-sheet-reset" class="btn ghost tiny">清除全部自制动作(回退参数猫)</button>
      </div>
      <div class="cfg-block wide"><h3>大小</h3>
        <div class="pet-mode-row" id="pet-scale-row">
          ${[0.75, 1, 1.25, 1.5].map(v => `
            <label class="small"><input type="radio" name="pet-scale" value="${v}"
              ${Number(CFG.persona.pet_scale || 1) === v ? "checked" : ""}>${v * 100}%</label>`).join("")}
        </div>
        <div class="muted tiny">整体缩放: 猫、待办卡、气泡和点击范围一起变(窗口也跟着缩放), 即点即生效。
          ${[0.75, 1, 1.25, 1.5].includes(Number(CFG.persona.pet_scale || 1)) ? "" : `当前为自定义缩放 ${esc(String(CFG.persona.pet_scale))}×。`}</div>
      </div>
      <div class="cfg-block wide"><h3>免打扰时段</h3>
        <div class="frow-2">
          <label class="frow col"><span>开始时间</span>
            <input id="cfg-persona-dnd_start" placeholder="23:00" value="${esc(CFG.persona.dnd_start || "")}"></label>
          <label class="frow col"><span>结束时间</span>
            <input id="cfg-persona-dnd_end" placeholder="08:00" value="${esc(CFG.persona.dnd_end || "")}"></label>
        </div>
        <div class="muted tiny">时段内桌宠不弹气泡、不摇摆(消息仍照常入库); 留空关闭。可以跨天, 如 23:00 – 08:00。</div>
      </div>
      <div id="cfg-result" class="small"></div>`;
    bindPetPage();
    restoreResult();   // 重渲染(保存触发的 config 广播)后回填刚才的反馈, 别让用户以为没点上
  },
};

/* 当前参数猫的名字(设置页状态行用; 解析失败一律叫"小黑") */
function petDesignName() {
  try { return normalizeDesign(JSON.parse(CFG.persona.pet_design || "{}")).name; }
  catch { return "小黑"; }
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
   所以把最近一次反馈存模块级, 重渲染后回填。 */
let lastResult = null;
function showResult(text, ok) {
  lastResult = { text, ok, at: Date.now() };
  paintResult();
}
function paintResult() {
  const el = $("#cfg-result");
  if (!el || !lastResult) return;
  // 超过 12 秒的旧反馈不再回填(用户早已离开那一步操作)
  if (Date.now() - lastResult.at > 12_000) return;
  el.textContent = lastResult.text;
  el.className = lastResult.ok ? "small tag-ok" : "small tag-no";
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
      const label = { parametric: "参数猫", builtin: "内置素材", custom: "我的专属" }[mode];
      try {
        await putConfig({ persona: { pet_mode: mode } });
        showResult(`✓ 已切换为${label}`, true);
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
      <button class="pet-card" data-id="${p.id}" title="${p.name}">
        <canvas width="96" height="96"></canvas><span>${p.name}</span>
      </button>`).join("");
    grid.querySelectorAll("canvas").forEach((cv, i) => drawPreview(cv, PET_PRESETS[i].design));
    syncPresetSelection();
    grid.querySelectorAll(".pet-card").forEach((b, i) => {
      b.onclick = () => saveParamDesign(PET_PRESETS[i].design,
        `✓ 已切换为「${PET_PRESETS[i].name}」(桌宠已热切换)`);   // 选中态由 syncPresetSelection 统一刷
    });
    $("#btn-pet-ai").onclick = () => {
      // 把开场白填进聊天输入框: 捏猫由对话 agent 的 design_pet 工具落地(MCP 外部 AI 同款)
      const say = "帮我捏一只桌宠猫: ";
      const inp = $("#input") || $("#h-input");
      if (inp) { inp.value = say; inp.focus(); }
      toast("开场白已填进对话框, 描述完直接发送, 比如再加上「大橘色虎斑, 圆一点, 异瞳」");
    };
    $("#btn-pet-default").onclick = () => saveParamDesign(DEFAULT_DESIGN, "✓ 已恢复默认小黑");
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
          data-id="${p.id}" title="动作: ${p.actions.join(" / ")}">
          <img src="pets/${p.id}/preview.webp" alt="${p.name}"><span>${p.name}</span>
        </button>`).join("");
      grid.querySelectorAll(".pet-card").forEach(b => {
        b.onclick = async () => {
          grid.querySelectorAll(".pet-card").forEach(x => x.classList.remove("sel"));
          b.classList.add("sel");
          try {
            await putConfig({
              persona: { pet_mode: "builtin", pet_builtin: b.dataset.id } });
            showResult(`✓ 已选择「${b.querySelector("span").textContent}」(桌宠已热切换)`, true);
          } catch (err) {
            showResult(`✗ ${err.message}`, false);
          }
        };
      });
    } catch {
      grid.innerHTML = '<span class="muted tiny">内置宠物素材缺失(web/pets/)</span>';
    }
  })();
  // 自制动态宠物: 各动作复制提示词(后端加载) / 上传视频 → 后台合并重建
  document.querySelectorAll(".pet-copy").forEach(b => {
    b.onclick = () => {
      const txt = PET_PROMPTS[b.dataset.act];
      if (!txt) { toast("提示词还没加载出来, 稍后再点"); return; }
      navigator.clipboard.writeText(txt);
      b.textContent = "✓ 已复制";
      setTimeout(() => { b.textContent = "复制提示词"; }, 2000);
    };
  });
  // 提示词异步填充(T51: 真相源在后端 /api/pet/prompts)
  loadPetPrompts().then(() => {
    document.querySelectorAll("[data-prompt-act]").forEach(el => {
      const txt = PET_PROMPTS[el.dataset.promptAct];
      el.textContent = txt || "提示词加载失败(后端 /api/pet/prompts 不可达)";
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
      tag.textContent = "✓ 已生效";
      sum.appendChild(tag);
    }
    const row = box.querySelector(".pet-act-ops > .small");
    if (row) { row.className = "small tag-ok"; row.textContent = "✓ 已生效"; }
  };
  document.querySelectorAll(".pet-video-file").forEach(inp => {
    inp.onchange = async () => {
      const f = inp.files[0];
      if (!f) return;
      const act = inp.dataset.act;
      const status = document.querySelector(`[data-status="${act}"]`);
      const rowMark = document.querySelector(
        `.pet-video-file[data-act="${act}"]`)?.closest(".pet-act")?.querySelector(".pet-act-ops > .small");
      const t0 = Date.now();
      const tick = setInterval(() => {
        if (status) status.innerHTML =
          `<span class="muted">解析中 ${Math.round((Date.now() - t0) / 1000)}s: 抽帧 → AI抠图 → 跨动作对齐合并…(视频越长越久, 请留在本页)</span>`;
      }, 1000);
      if (rowMark) { rowMark.className = "small muted"; rowMark.textContent = "解析中…"; }
      if (status) status.innerHTML = `<span class="muted">已选择 ${esc(f.name)}, 开始解析…</span>`;
      try {
        const fd = new FormData();
        fd.append("file", f);
        fd.append("action", act);
        const r = await (await api("/pet/video", { method: "POST", body: fd })).json();
        clearInterval(tick);
        if (r.applied) {
          if (status) status.innerHTML =
            `<span class="tag-ok">✓ 解析完成, 已生效(${esc(f.name)}; 当前动作: ${Object.keys(r.actions).join(" / ")}) — 桌宠已热切换</span>`;
          markApplied(act);
        } else {
          if (rowMark) { rowMark.className = "small muted"; rowMark.textContent = "已保存(待待机)"; }
          if (status) status.innerHTML = `<span class="muted">${esc(r.message || "已保存")}</span>`;
        }
      } catch (e) {
        clearInterval(tick);
        if (rowMark) { rowMark.className = "small muted"; rowMark.textContent = "未上传"; }
        if (status) status.innerHTML = `<span class="tag-no">✗ 解析失败: ${esc(e.message)}</span>`;
      }
      inp.value = "";  // 允许重选同一文件
    };
  });
  $("#btn-sheet-reset").onclick = async () => {
    if (!(await confirmBox({
      title: "清除全部自制动作视频？",
      body: "桌宠立刻回退到内置形象；要重新上传视频才能恢复动态形象。",
      ok: "清除", danger: true,
    }))) return;
    await withBusy($("#btn-sheet-reset"), async () => {
      await api("/pet/video", { method: "DELETE" });  // 清原始视频+配置, WS 广播回退
      showResult("✓ 已清除自制动作(回退参数猫)", true);
      openSettings("pet");
    }, "清除中…");
  };
  /* 大小(T52): 四档即点即存 → WS config 广播 → 桌宠窗读 pet_scale 热缩放 */
  document.querySelectorAll('input[name="pet-scale"]').forEach(r => {
    r.onchange = async () => {
      const v = Number(document.querySelector('input[name="pet-scale"]:checked').value);
      try {
        await putConfig({ persona: { pet_scale: v } });
        showResult(`✓ 桌宠大小已调整为 ${v * 100}%`, true);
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
        res.textContent = r.persisted ? "✓ 免打扰时段已保存" : "✓ 已生效(本次运行内, 写不回配置文件)";
        res.className = "small tag-ok";
      } catch (err) {
        const res = $("#cfg-result");
        res.textContent = `✗ ${err.message}`;
        res.className = "small tag-no";
      }
    };
  });

  /* 桌宠窗口显隐: 之前只有「显示宠物」, 点了永远传 on:true —— 开得了收不了。
     现在先问桌面壳「现在开着吗」, 按钮跟着状态走, 点一下就翻面。
     (这里不能用 await: bindPetPage 不是 async, 一个 await 就能让整个模块语法出错,
      连带整个 app 起不来 —— 语法错误不报错, 只是页面全白。) */
  const petBtn = $("#btn-pet-toggle");
  if (petBtn) {
    const label = petBtn.querySelector("span");
    const paint = (on) => {
      if (label) label.textContent = on ? "隐藏宠物" : "显示宠物";
      petBtn.classList.toggle("primary", on);
    };
    const t = window.__TAURI_INTERNALS__;
    let visible = false;
    Promise.resolve(t.invoke("get_pet_visible"))
      .then(v => { visible = !!v; paint(visible); })
      .catch(() => paint(false));   // 问不到就先当没开
    petBtn.onclick = async () => {
      const next = !visible;
      try {
        await t.invoke("set_pet_mode", { on: next });
        visible = next;
        paint(visible);
        const res = $("#cfg-result");
        res.textContent = visible ? "✓ 桌宠窗口已打开" : "✓ 桌宠窗口已收起";
        res.className = "small tag-ok";
      } catch (e) { toast(`切换失败: ${e.message}`, "no"); }
    };
  }
}

const SECTIONS = [
  statusSection, uiSection, modelSection, personaSection, alertsSection, petSection,
];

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
  nav.innerHTML = SECTIONS.map(s => `
    <button class="scat ${s.id === activeCat ? "active" : ""}" data-cat="${s.id}"
      role="tab" aria-selected="${s.id === activeCat}">${ic(s.icon, "sm")}<span>${s.title}</span></button>`).join("");
  nav.querySelectorAll(".scat").forEach(b => { b.onclick = () => openSettings(b.dataset.cat); });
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
    // 骨架屏已把原内容清掉了: 失败不换成错误文案的话, 这里会永远脉动下去
    if (seq === settingsSeq) showLoadError(body, e);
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
        retrieval_k: int("cfg-memory-retrieval_k", 6),
        max_candidates: int("cfg-memory-max_candidates", 6),
        vector_threshold: num("cfg-memory-vector_threshold", 0.3),
        summarize_after: int("cfg-memory-summarize_after", 40),
        query_rewrite: on("cfg-memory-query_rewrite"),
      };
    } else if (part === "triggers") {
      body.triggers = [...document.querySelectorAll(".trig-row")].map(r => {
        const style = r.querySelector(".t-style").value;
        const promptEl = r.nextElementSibling?.classList.contains("trig-prompt")
          ? r.nextElementSibling.querySelector(".t-prompt") : null;
        return {
          name: r.querySelector(".t-name").value.trim() || "未命名",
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
      body.proactivity = {
        level: int("cfg-proactivity-level", CFG?.proactivity?.level ?? 4),
        p2_cooldown_hours: num("cfg-proactivity-p2_cooldown_hours", 4),
        due_ahead_min: num("cfg-proactivity-due_ahead_min", 30),
        stale_days: num("cfg-proactivity-stale_days", 0),
      };
    }
  }
  try {
    const r = await putConfig(body);
    const out = $("#cfg-result");
    // 后端写不回文件(如 compose 里 config.yaml 挂成只读)时不能谎报已保存
    out.textContent = !r.ok ? "保存失败"
      : r.persisted === false ? "⚠ 本次运行已生效, 但没能写入 config.yaml(文件只读?), 重启后会退回"
      : "✓ 已保存并即时生效";
    out.className = "small " + (r.ok && r.persisted !== false ? "tag-ok" : "tag-no");
  } catch (e) {
    const msg = String(e.message);
    if (msg.includes("409")) {
      // 别的窗口(桌面壳/浏览器另一页)刚保存过: 本页表单已是旧值, 不能再盖一遍
      $("#cfg-result").textContent =
        "⚠ 配置已被其他窗口修改, 本页表单已过期 —— 请重新进入本页查看最新值, 确认无误后再改";
      $("#cfg-result").className = "small tag-warn";
      return;
    }
    $("#cfg-result").textContent = `✗ ${e.message}`;
    $("#cfg-result").className = "small tag-no";
  }
}
