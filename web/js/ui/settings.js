/* 设置面板: 运行状态 + 本机界面偏好 + 页面可编辑配置(模型/向量/人设/触发器/推送/桌宠). */
import { api } from "../api.js";
import { $, confirmBox, esc, showLoadError, showSkeleton, toast, withBusy } from "../dom.js";
import { ic } from "../icons.js";
import { FONT_SIZES, currentFs, setFontScale } from "../typography.js";
import { currentTheme, setTheme } from "../theme.js";
import { state, inTauri } from "../store.js";
import { toggleWebPush } from "../push.js";
import { openSetup } from "./setup.js";

let CFG = null;  // 最近一次 GET /api/config 的返回

/* 保存配置后会整页刷新设置面板, 旧请求晚到不能把旧数据盖回新面板 */
let settingsSeq = 0;

export async function refreshSettings() {
  const seq = ++settingsSeq;
  /* 先铺骨架再发请求: 首次打开设置时, /settings 没回来的半秒里右栏是一片纯空白, 像没加载完 */
  showSkeleton($("#settings-body"), 5);
  try {
    const s = await (await api("/settings")).json();
    if (seq !== settingsSeq) return;
    const llm = s.llm.configured ? `<span class="tag-ok">✓ ${esc(s.llm.model)}</span>` : `<span class="tag-no">✗ 未配置</span>`;
    const usage = s.usage ? `<div class="kv"><b>用量(本进程)</b><span>${s.usage.calls} 次 / ${s.usage.completion_tokens || 0} tok</span></div>` : "";
    $("#settings-body").innerHTML = `
      <details open><summary>运行状态</summary>
        <div class="kv"><b>LLM</b><span>${llm}</span></div>
        <div class="kv"><b>视觉</b><span>${s.llm.vision ? `<span class="tag-ok">✓</span>` : `<span class="tag-warn">— 未启用</span>`}</span></div>
        <div class="kv"><b>记忆检索</b><span>${s.embedding.enabled ? `<span class="tag-ok">✓ ${esc(s.embedding.model || "on")}</span>` : `<span class="tag-warn">关键词检索</span>`}</span></div>
        <div class="kv"><b>消息</b><span>${s.counts.messages}</span></div>
        <div class="kv"><b>记忆</b><span>${s.counts.memories}</span></div>
        <div class="kv"><b>待办</b><span>${s.counts.open_tasks}</span></div>
        <div class="kv"><b>主动触发</b><span>${s.triggers_enabled.length ? esc(s.triggers_enabled.join(", ")) : "未启用"}</span></div>
        ${usage}
        <div class="kv"><b>后端</b><span class="small">${esc(state.backend || location.origin)}</span></div>
        <button id="btn-change-backend" class="btn ghost block small">更换后端地址…</button>
      </details>
      <div id="config-editor">配置加载中…</div>`;
    $("#btn-change-backend").onclick = () => openSetup();
    await loadConfigEditor();
  } catch (e) {
    // 骨架屏已把原内容清掉了: 失败不换成错误文案的话, 这里会永远脉动下去
    if (seq === settingsSeq) showLoadError($("#settings-body"), e);
    console.error(e);
  }
}

function field(label, id, value) {
  return `<label class="frow"><span>${label}</span><input id="${id}" value="${esc(value ?? "")}" autocomplete="off"></label>`;
}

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

let cfgSeq = 0;

export async function loadConfigEditor() {
  const seq = ++cfgSeq;
  try {
    CFG = await (await api("/config")).json();
  } catch (e) {
    if (seq !== cfgSeq) return;
    // 之前这里直接抛出去, 整块面板永远停在"配置加载中…"——连新加的字号设置都看不见
    $("#config-editor").innerHTML =
      `<div class="empty">读不到配置: ${esc(e.message)}<br>后端没在跑或地址不对, 可在上方「更换后端地址」里改</div>`;
    return;
  }
  if (seq !== cfgSeq) return;  // 迟到的旧配置不得覆盖新一层面板
  const t = CFG.llm, e = CFG.embedding;
  // 界面偏好只影响这一台设备(localStorage), 和下面那些写进 config.yaml 的东西不是一类, 所以单独成组
  const now = currentFs();
  const themeNow = currentTheme();
  const cfgUi = `
    <details open><summary>界面 (本机)</summary>
      <div class="frow col"><span>字号</span>
        <div class="seg" id="ui-fs">
          ${FONT_SIZES.map(([px, label]) =>
            `<button type="button" data-fs="${px}" class="${px === now ? "active" : ""}">${label}</button>`).join("")}
        </div></div>
      <div class="frow col"><span>主题</span>
        <div class="seg" id="ui-theme">
          ${[["light", "浅色"], ["dark", "深色"]].map(([v, label]) =>
            `<button type="button" data-theme-val="${v}" class="${v === themeNow ? "active" : ""}">${label}</button>`).join("")}
        </div></div>
      <div class="muted tiny">以上两项只作用于这一台设备（存在本机），不会写进后端配置</div>
    </details>`;
  const cfgLLM = `
    <details><summary>模型 (LLM)</summary>
      ${field("LLM 地址 (OpenAI 兼容)", "cfg-llm-base_url", t.base_url)}
      ${field("模型名", "cfg-llm-model", t.model)}
      ${field("视觉模型 (可空)", "cfg-llm-vision_model", t.vision_model)}
      <label class="frow"><span>API Key</span><input type="password" id="cfg-llm-api_key" placeholder="${t.api_key_set ? "已配置, 留空不修改" : "未配置"}" autocomplete="off"></label>
      ${field("思考等级(主对话)", "cfg-llm-thinking", t.thinking)}
      ${field("思考等级(内部调用)", "cfg-llm-utility_thinking", t.utility_thinking)}
    </details>`;
  const cfgEmb = `
    <details><summary>向量检索</summary>
      <label class="frow"><span>启用</span><input type="checkbox" id="cfg-embedding-enabled" ${e.enabled ? "checked" : ""}></label>
      ${field("Embedding 模型 (空=关键词回退)", "cfg-embedding-model", e.model)}
      <label class="frow"><span>API Key</span><input type="password" id="cfg-embedding-api_key" placeholder="${e.api_key_set ? "已配置, 留空不修改(空=复用LLM)" : "未配置(空=复用LLM)"}" autocomplete="off"></label>
    </details>`;
  const cfgPersona = `
    <details><summary>人设与记忆</summary>
      <label class="frow col"><span>人设 (persona.style)</span><textarea id="cfg-persona-style" rows="4">${esc(CFG.persona.style)}</textarea></label>
      <label class="frow"><span>自动抽取记忆</span><input type="checkbox" id="cfg-memory-auto_extract" ${CFG.memory.auto_extract ? "checked" : ""}></label>
      <label class="frow"><span>桌宠免打扰开始</span><input id="cfg-persona-dnd_start" placeholder="HH:MM, 留空关闭 (如 23:00)" value="${esc(CFG.persona.dnd_start || "")}"></label>
      <label class="frow"><span>桌宠免打扰结束</span><input id="cfg-persona-dnd_end" placeholder="HH:MM (如 08:00)" value="${esc(CFG.persona.dnd_end || "")}"></label>
    </details>`;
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
  const cfgTriggers = `
    <details><summary>主动触发器</summary>
      <div id="trig-list">${trigRows || '<div class="muted small">暂无触发器</div>'}</div>
      <button id="btn-trig-add" class="btn ghost small">＋ 添加触发器</button>
    </details>`;
  const p = CFG.push;
  const pa = CFG.proactivity || {};
  const PA_LEVELS = [
    ["0", "0 · 纯被动(消息只进「Echo 提醒」, 不弹不推)"],
    ["2", "2 · 仅到期提醒(P0)"],
    ["3", "3 · 到期提醒 + 早报晚报(P1)"],
    ["4", "4 · 全开, 主动唠叨每日≤1条(P2)"],
    ["5", "5 · 全开, 主动唠叨每日≤2条(P2 放宽)"],
  ];
  const cfgProactivity = `
    <details><summary>主动性 (打扰预算)</summary>
      <label class="frow"><span>主动性等级</span>
        <select id="cfg-proactivity-level">
          ${PA_LEVELS.map(([v, label]) => `<option value="${v}" ${String(pa.level ?? 4) === v ? "selected" : ""}>${label}</option>`).join("")}
        </select></label>
      ${field("P2 冷却(小时)", "cfg-proactivity-p2_cooldown_hours", pa.p2_cooldown_hours ?? 4)}
      ${field("到期提前提醒(分钟)", "cfg-proactivity-due_ahead_min", pa.due_ahead_min ?? 30)}
      ${field("久违话题阈值(天, 0=关)", "cfg-proactivity-stale_days", pa.stale_days ?? 14)}
      <div class="muted tiny">所有主动消息都会存入「Echo 提醒」会话; 等级只决定是否弹通知/推送</div>
    </details>`;
  const cfgPush = `
    <details><summary>推送转发 (可选, 主通道为客户端直连)</summary>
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
    </details>`;
  // 桌宠图生视频提示词: 综合 即梦/Seedance 官方公式(运动+运镜分离、动作慢而连续、必写稳定词)、
  // 阿里云万相指南(固定镜头需显式声明)、hatch-pet 身份锁与特效禁令(无速度线/阴影/残影),
  // 移动类动作用"侧面视角+跑步机式原地运动+体型恒定+首尾姿态衔接"写法(防前跑/远离镜头/忽大忽小)。
  // 四动作 ↔ 桌宠行为状态机: idle 待机循环 / wander 悠闲漫步(自动触发) / run 跑步(跟随鼠标) / click 互动(单击)。
  const PET_PROMPTS = {
    idle: [
      "【角色】以参考图为唯一形象依据: 这只宠物的品种、毛色、花纹、五官、体型、比例、剪影与照片完全一致，全程外观不变；不添加服饰配件，不改变物种，不出现照片中没有的其他元素",
      "【动作】原地待机: 身体轻微呼吸起伏，偶尔眨一次眼，耳朵或尾巴小幅轻摆；所有动作缓慢、柔和、连续，幅度小；首尾姿态一致，可无缝循环",
      "【镜头】固定镜头、固定机位，一镜到底；禁止推拉摇移、变焦、旋转、晃动、景别变化",
      "【画面】纯白背景；宠物全身完整、居中，任何部位不出画、不裁切、不被遮挡；画面稳定，主体不变形、不扭曲、不僵硬；无阴影(含脚下投影)、无文字、无水印、无其他人物/动物/物体、无场景切换、无速度线/光晕/粒子等特效",
      "【时长】2-4 秒，只做这一组待机动作",
    ].join("\n"),
    wander: [
      "【角色】以参考图为唯一形象依据: 这只宠物的品种、毛色、花纹、五官、体型、比例、剪影与照片完全一致，全程外观与体型大小不变；不添加服饰配件，不改变物种",
      "【动作】悠闲漫步(侧面视角): 朝画面一侧缓慢行走 2-3 步 → 停顿半秒 → 做一个小动作(歪头/嗅探地面/轻摇尾巴任选其一) → 再走回起始位置；像在跑步机上行走，身体位置不发生前后位移，不靠近也不远离镜头；步态慢而放松，首尾姿态一致，可无缝循环",
      "【镜头】固定镜头、固定机位、侧面全身视角，一镜到底；禁止推拉摇移、变焦、旋转、晃动、景别变化",
      "【画面】纯白背景；宠物全身完整、居中，任何部位不出画、不裁切、不被遮挡；画面稳定，体型比例与参考图一致、不变形、不僵硬；无阴影(含脚下投影)、无文字、无水印、无其他人物/动物/物体、无场景切换、无速度线/光晕/粒子等特效",
      "【时长】3-5 秒，只做这一组漫步动作",
    ].join("\n"),
    run: [
      "【角色】以参考图为唯一形象依据: 这只宠物的品种、毛色、花纹、五官、体型、比例、剪影与照片完全一致，全程外观与体型大小不变；不添加服饰配件，不改变物种",
      "【动作】原地小跑(侧面视角): 四肢快速交替、步频轻快，像在跑步机上奔跑，身体位置不发生前后位移，不靠近也不远离镜头；身体随步伐轻微自然起伏，耳朵尾巴随之摆动；步态连贯，首尾姿态一致，可无缝循环",
      "【镜头】固定镜头、固定机位、侧面全身视角，一镜到底；禁止推拉摇移、变焦、旋转、晃动、景别变化",
      "【画面】纯白背景；宠物全身完整、居中，任何部位不出画、不裁切、不被遮挡；画面稳定，体型比例与参考图一致、不变形、不僵硬；无阴影(含脚下投影)、无文字、无水印、无其他人物/动物/物体、无场景切换、无速度线/尘土/光晕等特效",
      "【时长】2-4 秒，只做原地跑步动作",
    ].join("\n"),
    click: [
      "【角色】以参考图为唯一形象依据: 这只宠物的品种、毛色、花纹、五官、体型、比例、剪影与照片完全一致，全程外观不变；不添加服饰配件，不改变物种，不出现照片中没有的其他元素",
      "【动作】互动打招呼: 抬起一只前爪向镜头轻轻挥动一次(或歪头+眨眼一次)；动作只做一次，幅度小而清晰，做完回到初始姿态，首尾一致",
      "【镜头】固定镜头、固定机位，一镜到底；禁止推拉摇移、变焦、旋转、晃动、景别变化",
      "【画面】纯白背景；宠物全身完整、居中，任何部位不出画、不裁切、不被遮挡；画面稳定，主体不变形、不扭曲、不僵硬；无阴影(含脚下投影)、无文字、无水印、无其他人物/动物/物体、无场景切换、无速度线/光晕/粒子等特效",
      "【时长】2-4 秒，只做这一个互动动作",
    ].join("\n"),
  };
  const petMode = CFG.persona.pet_mode || "builtin";
  // 已生效的自制动作(从 pet_meta 读, 用于各动作状态标记)
  let appliedActs = [];
  try {
    appliedActs = (JSON.parse(CFG.persona.pet_meta || "{}").actions || []).map(a => a.name);
  } catch {}
  const sheetStatus = petMode !== "custom"
    ? `<span class="tag-ok">内置宠物</span>`
    : CFG.persona.pet_sheet_id
      ? `<span class="tag-ok">✓ 动态形象(${appliedActs.join(" / ")})</span>`
      : `<span class="muted">未上传视频</span>`;
  // 四动作 ↔ 桌宠行为状态机: idle 必选(平时循环), wander 悠闲漫步(自动), run 跑步(跟随鼠标), click 单击互动
  // 兼容: 旧素材的 walk 行在桌宠端会自动充当 wander/run(未上传新动作时)
  const ACT_META = {
    idle: { label: "① 待机(必选 · 平时循环播放)", short: "待机" },
    wander: { label: "② 悠闲漫步(可选 · 每隔一会儿自己遛达)", short: "漫步" },
    run: { label: "③ 跑步(可选 · 开「跟随鼠标」时朝鼠标跑)", short: "跑步" },
    click: { label: "④ 互动(可选 · 单击宠物时播放)", short: "互动" },
  };
  const petActBlocks = Object.entries(ACT_META).map(([act, m]) => `
    <details class="pet-act">
      <summary>${m.label}${appliedActs.includes(act) ? '<span class="tag-ok">✓ 已生效</span>' : ""}</summary>
      <div class="prompt-text">${esc(PET_PROMPTS[act])}</div>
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
  const cfgPet = `
    <details><summary>桌宠模式</summary>
      <div class="pet-mode-row">
        <label class="small"><input type="radio" name="pet-mode" value="builtin" ${petMode !== "custom" ? "checked" : ""}>内置宠物(开箱即用)</label>
        <label class="small"><input type="radio" name="pet-mode" value="custom" ${petMode === "custom" ? "checked" : ""}>我的专属(AI 生成)</label>
      </div>
      <div id="pet-builtin-area" ${petMode === "custom" ? "hidden" : ""}>
        <div class="muted tiny">点一只小伙伴即用(待机/走/跑/互动动画); 桌宠窗口悬停形象可开「跟随鼠标」</div>
        <div id="pet-builtin-grid" class="pet-grid"><span class="muted tiny">加载中…</span></div>
      </div>
      <div id="pet-custom-area" ${petMode === "custom" ? "" : "hidden"}>
        <b class="small">自制 AI 动态宠物(照片 → 图生视频 → 上传即用)</b>
        <div class="muted tiny">第 1 步: 准备一张清晰的宠物照片(正面全身、光线充足最佳)</div>
        <div class="muted tiny">第 2 步: 复制各动作的提示词, 和「同一张照片」一起交给图生视频平台(豆包/即梦/可灵, 开「角色一致性」), 分别生成 2-4 秒纯白背景视频; 动作幅度小、画面稳定最重要, 镜头一动就废</div>
        <div class="muted tiny">第 3 步: 把生成的视频按动作分别上传 — 后台自动抽帧抠图、跨动作对齐合并成一套动画, 上传即生效(桌宠热切换)</div>
        ${petActBlocks}
        <button id="btn-sheet-reset" class="btn ghost tiny block">清除全部自制动作(回退内置宠物)</button>
      </div>
      <div class="kv small"><b>当前状态</b><span>${sheetStatus}</span></div>
      ${inTauri()
        ? `<button id="btn-pet-toggle" class="btn block">${ic("paw", "sm")}<span>进入桌宠模式</span></button>`
        : `<div class="muted small">桌宠模式在桌面应用内可用(浏览器无此能力)</div>`}
    </details>`;
  $("#config-editor").innerHTML = `
    ${cfgUi}${cfgLLM}${cfgEmb}${cfgPersona}${cfgTriggers}${cfgPush}${cfgProactivity}${cfgPet}
    <button id="btn-save-config" class="btn primary block">保存全部配置 (写入后端 config.yaml)</button>
    <div id="cfg-result" class="small"></div>`;
  // 字号: 即点即生效, 只写 localStorage(不进下面的"保存全部配置")
  $("#ui-fs").querySelectorAll("button").forEach(b => {
    b.onclick = () => {
      setFontScale(+b.dataset.fs);
      $("#ui-fs").querySelectorAll("button").forEach(x => x.classList.toggle("active", x === b));
    };
  });
  // 主题: 交给 theme.js 统一落状态, 它会把图标按钮和这里两边的 active 一起同步
  $("#ui-theme").querySelectorAll("button").forEach(b => {
    b.onclick = () => setTheme(b.dataset.themeVal);
  });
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
  // 模式切换: 即点即存, 后端 WS 广播 → 桌宠窗口热切换
  document.querySelectorAll('input[name="pet-mode"]').forEach(r => {
    r.onchange = async () => {
      const mode = document.querySelector('input[name="pet-mode"]:checked').value;
      $("#pet-builtin-area").toggleAttribute("hidden", mode !== "builtin");
      $("#pet-custom-area").toggleAttribute("hidden", mode !== "custom");
      try {
        await api("/config", { method: "PUT", body: JSON.stringify({ persona: { pet_mode: mode } }) });
        $("#cfg-result").textContent = mode === "builtin" ? "✓ 已切换为内置宠物" : "✓ 已切换为我的专属";
        $("#cfg-result").className = "small tag-ok";
      } catch (err) {
        $("#cfg-result").textContent = `✗ ${err.message}`;
        $("#cfg-result").className = "small tag-no";
      }
    };
  });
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
            await api("/config", { method: "PUT", body: JSON.stringify({
              persona: { pet_mode: "builtin", pet_builtin: b.dataset.id } }) });
            $("#cfg-result").textContent =
              `✓ 已选择「${b.querySelector("span").textContent}」(桌宠已热切换)`;
            $("#cfg-result").className = "small tag-ok";
          } catch (err) {
            $("#cfg-result").textContent = `✗ ${err.message}`;
            $("#cfg-result").className = "small tag-no";
          }
        };
      });
    } catch {
      grid.innerHTML = '<span class="muted tiny">内置宠物素材缺失(web/pets/)</span>';
    }
  })();
  // 自制动态宠物: 各动作复制提示词 / 上传视频 → 后台合并重建
  document.querySelectorAll(".pet-copy").forEach(b => {
    b.onclick = () => {
      navigator.clipboard.writeText(PET_PROMPTS[b.dataset.act]);
      b.textContent = "✓ 已复制";
      setTimeout(() => { b.textContent = "复制提示词"; }, 2000);
    };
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
      $("#cfg-result").textContent = "✓ 已清除自制动作(回退内置宠物)";
      $("#cfg-result").className = "small tag-ok";
      refreshSettings();
    }, "清除中…");
  };
  const petBtn = $("#btn-pet-toggle");
  if (petBtn) petBtn.onclick = async () => {
    try {
      const t = window.__TAURI_INTERNALS__;
      await t.invoke("set_pet_mode", { on: true });
    } catch (e) { toast(`切换失败: ${e.message}`, "no"); }
  };
  $("#btn-save-config").onclick = () => withBusy($("#btn-save-config"), saveConfig, "保存中…");
}

async function saveConfig() {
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
  const llm = { base_url: v("cfg-llm-base_url"), model: v("cfg-llm-model"),
    vision_model: v("cfg-llm-vision_model"), thinking: v("cfg-llm-thinking"),
    utility_thinking: v("cfg-llm-utility_thinking") };
  if (v("cfg-llm-api_key")) llm.api_key = v("cfg-llm-api_key");  // 留空 = 不修改
  const embedding = { enabled: on("cfg-embedding-enabled"), model: v("cfg-embedding-model") };
  if (v("cfg-embedding-api_key")) embedding.api_key = v("cfg-embedding-api_key");
  const persona = {
    dnd_start: v("cfg-persona-dnd_start"),
    dnd_end: v("cfg-persona-dnd_end"),
  };
  const styleEl = $("#cfg-persona-style");   // 节点不在就整个不发该字段, 别拿 undefined 覆盖人设
  if (styleEl) persona.style = styleEl.value;
  const body = {
    llm, embedding, persona,
    memory: { auto_extract: on("cfg-memory-auto_extract") },
    triggers: [...document.querySelectorAll(".trig-row")].map(r => {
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
    }),
    push: { provider: v("cfg-push-provider"), ntfy_url: v("cfg-push-ntfy_url"),
      ntfy_topic: v("cfg-push-ntfy_topic"), bark_url: v("cfg-push-bark_url"),
      ...(v("cfg-push-bark_key") ? { bark_key: v("cfg-push-bark_key") } : {}) },
    proactivity: {
      level: int("cfg-proactivity-level", CFG?.proactivity?.level ?? 4),
      p2_cooldown_hours: num("cfg-proactivity-p2_cooldown_hours", 4),
      due_ahead_min: num("cfg-proactivity-due_ahead_min", 30),
      stale_days: num("cfg-proactivity-stale_days", 0),
    },
  };
  try {
    const r = await (await api("/config", { method: "PUT", body: JSON.stringify(body) })).json();
    const out = $("#cfg-result");
    // 后端写不回文件(如 compose 里 config.yaml 挂成只读)时不能谎报已保存
    out.textContent = !r.ok ? "保存失败"
      : r.persisted === false ? "⚠ 本次运行已生效, 但没能写入 config.yaml(文件只读?), 重启后会退回"
      : "✓ 已保存并即时生效";
    out.className = "small " + (r.ok && r.persisted !== false ? "tag-ok" : "tag-no");
    refreshSettings();
  } catch (e) {
    $("#cfg-result").textContent = `✗ ${e.message}`;
    $("#cfg-result").className = "small tag-no";
  }
}
