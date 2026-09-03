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
        ${["morning_brief", "evening_review", "memory_reflection", "custom"].map(s =>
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
  const PET_PROMPT = [
    "【角色】参考图中的宠物，毛色、花纹、五官、体型与照片完全一致，全程外形与比例不变",
    "【动作】原地轻微呼吸起伏，偶尔眨眼，尾巴轻轻摇摆，动作轻微幅度小，首尾帧衔接自然，可无缝循环",
    "【镜头】全程固定镜头、固定机位原地拍摄，禁止推拉摇移、变焦、镜头晃动、画面缩放",
    "【画面】角色全身完整不出画，纯白背景，无阴影、无文字水印、无特效、无场景切换",
    "【时长】2-4秒短动作",
  ].join("\n");
  const petMode = CFG.persona.pet_mode || "builtin";
  const avatarPreview = CFG.persona.avatar_id
    ? `${state.backend}/api/files/${CFG.persona.avatar_id}` : "assets/pet-default.png";
  const sheetStatus = petMode !== "custom"
    ? `<span class="tag-ok">内置宠物</span>`
    : CFG.persona.pet_sheet_id ? `<span class="tag-ok">✓ 动态形象已生效</span>`
      : `<span class="muted">静态形象</span>`;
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
        <b class="small">选项一 · 静态形象</b>
        <div class="pet-row">
          <img id="avatar-preview" src="${avatarPreview}" alt="形象">
          <div class="pet-ops-col">
            <label class="btn primary small" style="display:inline-block">上传图片并使用
              <input type="file" id="avatar-file" accept="image/png,image/jpeg,image/webp" hidden>
            </label>
            <button id="btn-avatar-reset" class="btn ghost small">恢复默认形象</button>
            <span class="muted tiny">照片在桌面浮动+摇摆, 后台自动抠背景/裁剪</span>
          </div>
        </div>
        <b class="small">选项二 · 动态形象(会做动作/表情)</b>
        <div class="pet-opt">
          <div class="muted tiny">第 1 步: 复制下面的通用提示词</div>
          <div class="prompt-text" id="pet-prompt-text">${esc(PET_PROMPT)}</div>
          <button id="btn-copy-prompt" class="btn ghost tiny">复制提示词</button>
          <div class="muted tiny" style="margin-top:6px">第 2 步: 拿「同一张照片 + 提示词」去豆包/即梦等图生视频平台, 开「角色一致性」, 生成 2-4 秒白底视频</div>
          <div class="muted tiny">第 3 步: 上传生成的视频, 点确认 — 后台自动抽帧抠图打包</div>
          <label class="btn primary small" style="display:inline-block;margin-top:4px">选择视频
            <input type="file" id="pet-video-file" accept="video/mp4,video/webm,video/quicktime,.mp4,.webm,.mov,.gif" hidden>
          </label>
          <span id="pet-video-name" class="small muted">未选择</span>
          <button id="btn-pet-video-use" class="btn primary small block" disabled>确认使用(后台自动处理)</button>
          <div id="pet-video-status" class="small"></div>
        </div>
        <button id="btn-sheet-reset" class="btn ghost tiny block">清除动态形象(回到静态)</button>
      </div>
      <div class="kv small"><b>当前状态</b><span>${sheetStatus}</span></div>
      ${inTauri()
        ? `<button id="btn-pet-toggle" class="btn block">🐾 进入桌宠模式</button>`
        : `<div class="muted small">桌宠模式在桌面应用内可用(浏览器无此能力)</div>`}
    </details>`;
  $("#config-editor").innerHTML = `
    ${cfgLLM}${cfgEmb}${cfgPersona}${cfgTriggers}${cfgPush}${cfgPet}
    <button id="btn-save-config" class="btn primary block">保存全部配置 (写入后端 config.yaml)</button>
    <div id="cfg-result" class="small"></div>`;
  $("#trig-list").querySelectorAll(".t-del").forEach(b => {
    b.onclick = () => b.closest(".trig-row").remove();
  });
  $("#btn-trig-add").onclick = () => {
    const div = document.createElement("div");
    div.className = "trig-row";
    div.innerHTML = `<input class="t-name" placeholder="名称"><input class="t-time" value="08:30">
      <select class="t-style">${["morning_brief", "evening_review", "custom"].map(s => `<option>${s}</option>`).join("")}</select>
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
  // 选项一: 静态图片 → 一个请求完成 上传+抠背景/裁剪归一+写配置, 桌宠热更新
  $("#avatar-file").onchange = async (e) => {
    const f = e.target.files[0];
    if (!f) return;
    $("#cfg-result").textContent = "处理中…(自动抠背景/裁剪)";
    $("#cfg-result").className = "small muted";
    try {
      const fd = new FormData();
      fd.append("file", f);
      const r = await (await api("/pet/avatar", { method: "POST", body: fd })).json();
      $("#avatar-preview").src = `${state.backend}/api/files/${r.id}?t=${Date.now()}`;
      $("#cfg-result").textContent = "✓ 静态形象已使用(桌面宠已热更新)";
      $("#cfg-result").className = "small tag-ok";
    } catch (err) {
      $("#cfg-result").textContent = `✗ ${err.message}`;
      $("#cfg-result").className = "small tag-no";
    }
  };
  $("#btn-avatar-reset").onclick = async () => {
    await api("/config", { method: "PUT", body: JSON.stringify({ persona: { avatar_id: "" } }) });
    $("#avatar-preview").src = "assets/pet-default.png";
  };
  // 选项二: 动态视频 → 上传后台自动处理, 确认即生效
  $("#btn-copy-prompt").onclick = () => {
    navigator.clipboard.writeText($("#pet-prompt-text").textContent);
    $("#btn-copy-prompt").textContent = "✓ 已复制";
  };
  let petVideoFile = null;
  $("#pet-video-file").onchange = (e) => {
    petVideoFile = e.target.files[0] || null;
    $("#pet-video-name").textContent = petVideoFile ? petVideoFile.name : "未选择";
    $("#btn-pet-video-use").disabled = !petVideoFile;
  };
  $("#btn-pet-video-use").onclick = async () => {
    if (!petVideoFile) return;
    const status = $("#pet-video-status");
    status.innerHTML = '<span class="muted">处理中: 抽帧 → 抠背景 → 打包动画…(约 10-60 秒)</span>';
    try {
      const fd = new FormData();
      fd.append("file", petVideoFile);
      const r = await (await api("/pet/video", { method: "POST", body: fd })).json();
      status.innerHTML = `<span class="tag-ok">✓ 动态形象已生效 (${r.frames} 帧) — 重进桌宠模式即可看到</span>`;
      refreshSettings();
    } catch (e) {
      status.innerHTML = `<span class="tag-no">失败: ${esc(e.message)}</span>`;
    }
  };
  $("#btn-sheet-reset").onclick = async () => {
    await api("/config", { method: "PUT", body: JSON.stringify({
      persona: { pet_sheet_id: "", pet_meta: "" } }) });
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
