/* 设置面板: 运行状态 + 页面可编辑配置(模型/向量/人设/触发器/推送/桌宠). */
import { api } from "../api.js";
import { $, esc } from "../dom.js";
import { state, inTauri } from "../store.js";
import { openSetup } from "./setup.js";

let CFG = null;  // 最近一次 GET /api/config 的返回

export async function refreshSettings() {
  try {
    const s = await (await api("/settings")).json();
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
  } catch (e) { console.error(e); }
}

function field(label, id, value) {
  return `<label class="frow"><span>${label}</span><input id="${id}" value="${esc(value ?? "")}" autocomplete="off"></label>`;
}

export async function loadConfigEditor() {
  CFG = await (await api("/config")).json();
  const t = CFG.llm, e = CFG.embedding;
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
      <button class="btn ghost t-del" title="删除">✕</button>
    </div>`).join("");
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
      ${field("ntfy 地址", "cfg-push-ntfy_url", p.ntfy_url)}
      ${field("ntfy topic", "cfg-push-ntfy_topic", p.ntfy_topic)}
      ${field("bark 地址", "cfg-push-bark_url", p.bark_url)}
      ${field("bark key", "cfg-push-bark_key", p.bark_key)}
    </details>`;
  // 桌宠图生视频提示词: 综合 即梦/Seedance 官方公式(运动+运镜分离、动作慢而连续、必写稳定词)、
  // 阿里云万相指南(固定镜头需显式声明)、hatch-pet 身份锁与特效禁令(无速度线/阴影/残影)整理。
  // 三个动作对应桌宠状态机: idle 待机循环 / click 单次互动 / walk 跟随移动。
  const PET_PROMPTS = {
    idle: [
      "【角色】以参考图为唯一形象依据: 这只宠物的品种、毛色、花纹、五官、体型、比例、剪影与照片完全一致，全程外观不变；不添加服饰配件，不改变物种，不出现照片中没有的其他元素",
      "【动作】原地待机: 身体轻微呼吸起伏，偶尔眨一次眼，耳朵或尾巴小幅轻摆；所有动作缓慢、柔和、连续，幅度小；首尾姿态一致，可无缝循环",
      "【镜头】固定镜头、固定机位，一镜到底；禁止推拉摇移、变焦、旋转、晃动、景别变化",
      "【画面】纯白背景；宠物全身完整、居中，任何部位不出画、不裁切、不被遮挡；画面稳定，主体不变形、不扭曲、不僵硬；无阴影(含脚下投影)、无文字、无水印、无其他人物/动物/物体、无场景切换、无速度线/光晕/粒子等特效",
      "【时长】2-4 秒，只做这一组待机动作",
    ].join("\n"),
    click: [
      "【角色】以参考图为唯一形象依据: 这只宠物的品种、毛色、花纹、五官、体型、比例、剪影与照片完全一致，全程外观不变；不添加服饰配件，不改变物种，不出现照片中没有的其他元素",
      "【动作】互动打招呼: 抬起一只前爪向镜头轻轻挥动一次(或歪头+眨眼一次)；动作只做一次，幅度小而清晰，做完回到初始姿态，首尾一致",
      "【镜头】固定镜头、固定机位，一镜到底；禁止推拉摇移、变焦、旋转、晃动、景别变化",
      "【画面】纯白背景；宠物全身完整、居中，任何部位不出画、不裁切、不被遮挡；画面稳定，主体不变形、不扭曲、不僵硬；无阴影(含脚下投影)、无文字、无水印、无其他人物/动物/物体、无场景切换、无速度线/光晕/粒子等特效",
      "【时长】2-4 秒，只做这一个互动动作",
    ].join("\n"),
    walk: [
      "【角色】以参考图为唯一形象依据: 这只宠物的品种、毛色、花纹、五官、体型、比例、剪影与照片完全一致，全程外观不变；不添加服饰配件，不改变物种，不出现照片中没有的其他元素",
      "【动作】原地小步行走: 四肢交替迈步、位置基本不动，步幅小、节奏均匀、速度缓慢，步态自然连续可循环；头部保持平稳，目视前方",
      "【镜头】固定镜头、固定机位，一镜到底；禁止推拉摇移、变焦、旋转、晃动、景别变化",
      "【画面】纯白背景；宠物全身完整、居中，任何部位不出画、不裁切、不被遮挡；画面稳定，主体不变形、不扭曲、不僵硬；无阴影(含脚下投影)、无文字、无水印、无其他人物/动物/物体、无场景切换、无速度线/尘土/光晕等特效",
      "【时长】2-4 秒，只做原地行走动作",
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
  // 三个动作 ↔ 桌宠状态机: idle 必选(平时循环), walk 跟随移动, click 单击互动
  const ACT_META = {
    idle: { label: "① 待机(必选 · 平时循环播放)", short: "待机" },
    walk: { label: "② 走路(可选 · 开「🐾跟随」时播放)", short: "走路" },
    click: { label: "③ 互动(可选 · 单击宠物时播放)", short: "互动" },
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
        <div class="muted tiny">点一只小伙伴即用(待机/走/跑/互动动画); 桌宠窗口悬停形象可开「🐾 跟随鼠标」</div>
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
        ? `<button id="btn-pet-toggle" class="btn block">🐾 进入桌宠模式</button>`
        : `<div class="muted small">桌宠模式在桌面应用内可用(浏览器无此能力)</div>`}
    </details>`;
  $("#config-editor").innerHTML = `
    ${cfgLLM}${cfgEmb}${cfgPersona}${cfgTriggers}${cfgPush}${cfgProactivity}${cfgPet}
    <button id="btn-save-config" class="btn primary block">保存全部配置 (写入后端 config.yaml)</button>
    <div id="cfg-result" class="small"></div>`;
  $("#trig-list").querySelectorAll(".t-del").forEach(b => {
    b.onclick = () => b.closest(".trig-row").remove();
  });
  $("#btn-trig-add").onclick = () => {
    const div = document.createElement("div");
    div.className = "trig-row";
    div.innerHTML = `<input class="t-name" placeholder="名称"><input class="t-time" value="08:30">
      <select class="t-style">${["morning_brief", "daily_plan", "evening_review", "custom"].map(s => `<option>${s}</option>`).join("")}</select>
      <label class="small"><input type="checkbox" class="t-on" checked>启用</label>
      <button class="btn ghost t-del">✕</button>`;
    div.querySelector(".t-del").onclick = () => div.remove();
    $("#trig-list").appendChild(div);
  };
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
  // 自制动态宠物: 三个动作各自复制提示词 / 上传视频 → 后台合并重建
  document.querySelectorAll(".pet-copy").forEach(b => {
    b.onclick = () => {
      navigator.clipboard.writeText(PET_PROMPTS[b.dataset.act]);
      b.textContent = "✓ 已复制";
      setTimeout(() => { b.textContent = "复制提示词"; }, 2000);
    };
  });
  document.querySelectorAll(".pet-video-file").forEach(inp => {
    inp.onchange = async () => {
      const f = inp.files[0];
      if (!f) return;
      const act = inp.dataset.act;
      const status = document.querySelector(`[data-status="${act}"]`);
      status.innerHTML = '<span class="muted">处理中: 抽帧 → 抠背景 → 跨动作对齐合并…(约 10-60 秒)</span>';
      try {
        const fd = new FormData();
        fd.append("file", f);
        fd.append("action", act);
        const r = await (await api("/pet/video", { method: "POST", body: fd })).json();
        if (r.applied) {
          status.innerHTML = `<span class="tag-ok">✓ 已生效 (当前动作: ${Object.keys(r.actions).join(" / ")})</span>`;
          refreshSettings();
        } else {
          status.innerHTML = `<span class="muted">${esc(r.message || "已保存")}</span>`;
        }
      } catch (e) {
        status.innerHTML = `<span class="tag-no">失败: ${esc(e.message)}</span>`;
      }
    };
  });
  $("#btn-sheet-reset").onclick = async () => {
    await api("/pet/video", { method: "DELETE" });  // 清原始视频+配置, WS 广播回退
    refreshSettings();
  };
  const petBtn = $("#btn-pet-toggle");
  if (petBtn) petBtn.onclick = async () => {
    try {
      const t = window.__TAURI_INTERNALS__;
      await t.invoke("set_pet_mode", { on: true });
    } catch (e) { alert(`切换失败: ${e.message}`); }
  };
  $("#btn-save-config").onclick = saveConfig;
}

async function saveConfig() {
  const v = (id) => $("#" + id)?.value?.trim() ?? "";
  const on = (id) => $("#" + id)?.checked ?? false;
  const llm = { base_url: v("cfg-llm-base_url"), model: v("cfg-llm-model"),
    vision_model: v("cfg-llm-vision_model"), thinking: v("cfg-llm-thinking"),
    utility_thinking: v("cfg-llm-utility_thinking") };
  if (v("cfg-llm-api_key")) llm.api_key = v("cfg-llm-api_key");  // 留空 = 不修改
  const embedding = { enabled: on("cfg-embedding-enabled"), model: v("cfg-embedding-model") };
  if (v("cfg-embedding-api_key")) embedding.api_key = v("cfg-embedding-api_key");
  const body = {
    llm, embedding,
    persona: {
      style: $("#cfg-persona-style").value,
      dnd_start: v("cfg-persona-dnd_start"),
      dnd_end: v("cfg-persona-dnd_end"),
    },
    memory: { auto_extract: on("cfg-memory-auto_extract") },
    triggers: [...document.querySelectorAll(".trig-row")].map(r => ({
      name: r.querySelector(".t-name").value.trim() || "未命名",
      type: "daily",
      time: r.querySelector(".t-time").value.trim() || "08:30",
      style: r.querySelector(".t-style").value,
      prompt: "", enabled: r.querySelector(".t-on").checked,
    })),
    push: { provider: v("cfg-push-provider"), ntfy_url: v("cfg-push-ntfy_url"),
      ntfy_topic: v("cfg-push-ntfy_topic"), bark_url: v("cfg-push-bark_url"),
      bark_key: v("cfg-push-bark_key") },
    proactivity: {
      level: parseInt(v("cfg-proactivity-level")) || 0,
      p2_cooldown_hours: parseFloat(v("cfg-proactivity-p2_cooldown_hours")) || 4,
      due_ahead_min: parseFloat(v("cfg-proactivity-due_ahead_min")) || 30,
      stale_days: parseFloat(v("cfg-proactivity-stale_days")) || 0,
    },
  };
  try {
    const r = await (await api("/config", { method: "PUT", body: JSON.stringify(body) })).json();
    $("#cfg-result").textContent = r.ok ? "✓ 已保存并即时生效" : "保存失败";
    $("#cfg-result").className = "small tag-ok";
    refreshSettings();
  } catch (e) {
    $("#cfg-result").textContent = `✗ ${e.message}`;
    $("#cfg-result").className = "small tag-no";
  }
}
