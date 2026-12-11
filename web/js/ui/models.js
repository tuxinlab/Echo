/* 设置 →「模型」: 供应商档案 + 模型切换/管理.
   每家供应商各存一份密钥和模型(后端 llm.providers); 启用哪家 = 把那家的连接写到运行时字段,
   网关下次调用即走这家。面板照 ZCode 的模型设置: 铺满可用高度, 左导航(国内/国外/本地/自定义)
   与右详情各自滚动 —— 整页不再被内容撑长, 左栏也不再是一根空白的立柱。 */
import { api } from "../api.js";
import { $, confirmBox, esc, promptBox, toast } from "../dom.js";
import { ic } from "../icons.js";
import { t } from "../i18n.js";
import {
  PROVIDER_CATALOG, REGION_LABEL, findPreset, findPresetByBase, keyRequired, logoHtml,
} from "../providers.js";

let S = null;        // GET /api/llm/settings: {version, active, providers[], llm, embedding}
let sel = null;      // 左导航当前项: {kind:"provider", id} | {kind:"general"} | {kind:"embedding"}
let mountSeq = 0;    // 重进本页时作废上一次还没回来的请求
let base = {};       // 连接表单的初始值: 用来判断"有没有没保存的修改"
let revealed = "";   // 点眼睛回填的密钥原文: 原样留着不算"改过"

/* ---------- 状态读取 ---------- */
const prof = id => S?.providers.find(p => p.id === id) || null;
const activeId = () => S?.active.provider || "";

/* 导航项/详情头用的"条目": 预设取目录里的, 用户自己加的取档案里的 */
function entryOf(id) {
  const preset = findPreset(id);
  if (preset) return preset;
  const p = prof(id);
  return { id, name: p?.name || t("models.otherCompat"), region: "custom",
           base: p?.base_url || "", icon: "plus", custom: true };
}
const modelList = id => prof(id)?.models || entryOf(id).models || [];

/* "active"=正在使用 / "ready"=密钥已存好可随时启用 / "off"=还没配置 */
function statusOf(id) {
  const p = prof(id);
  if (!p) return "off";
  if (id === activeId()) return "active";
  const e = entryOf(id);
  return p.api_key_set || e.noKey || !keyRequired(p.base_url || e.base) ? "ready" : "off";
}

/* ---------- 后端调用 ---------- */
/* 后端报错体是 {"detail": "…"}: 取出人话; 通用保存的 409(别处改过配置)换成能看懂的说法 */
/* api() 已把 {"detail":"…"} 抽成人话; 这里只补一个 err.status(409 判定要用) */
async function call(path, opts) {
  try {
    return await (await api(path, opts)).json();
  } catch (e) {
    const msg = String(e.message || e);
    const m = /^(\d+)\s/.exec(msg);          // api() 的错误前缀是 "<status> <人话>"
    const err = new Error(m ? msg.slice(m[0].length) : msg);
    err.status = m ? +m[1] : 0;
    throw err;
  }
}

/* 档案接口的回执: 就地更新本地状态(单档 + 当前启用 + 版本号), 不整页重取.
   每个会写配置的接口回来都要过这一道 —— 漏一个, 版本号就停在旧值,
   下一次通用保存会带着过期版本号被后端拒掉(409)。 */
function absorb(r) {
  if (r.provider) {
    const i = S.providers.findIndex(p => p.id === r.provider.id);
    if (i >= 0) S.providers[i] = r.provider; else S.providers.push(r.provider);
  }
  S.active = r.active || S.active;
  S.providers.forEach(p => { p.active = p.id === S.active.provider; });
  if (r.version !== undefined) S.version = r.version;
}
const refresh = async () => { S = await (await api("/llm/settings")).json(); };

async function saveProfile(id, patch) {
  const r = await call(`/llm/providers/${id}`, { method: "PUT", body: JSON.stringify(patch) });
  absorb(r);
  return r;
}

/* 全局项(通用设置/向量检索)走通用保存接口, 要带本页拿到的版本号.
   409 = 配置在别处被改过(另一个窗口/设备): 重新取一次状态, 表单里填的值还在, 再点一次保存即可 */
async function putGlobal(patch) {
  try {
    await call("/config", { method: "PUT", body: JSON.stringify({ version: S.version, ...patch }) });
  } catch (e) {
    if (e.status === 409) {
      await refresh().catch(() => {});
      throw new Error(t("models.changedElsewhere"));
    }
    throw e;
  }
  await refresh();
}

/* 执行一个操作: 期间禁用按钮, 失败给出人话提示. 不动按钮内容 —— 这些按钮里带着图标 */
async function run(btn, fn) {
  if (btn?.disabled) return;
  if (btn) btn.disabled = true;
  try { await fn(); }
  catch (e) { toast(`✗ ${e.message || e}`, "no"); }
  finally { if (btn) btn.disabled = false; }
}

/* ---------- 入口 ---------- */
export const modelSection = {
  id: "model", icon: "spark",
  get title() { return t("models.title"); },     // getter: 语言切换重渲染时取当前文案
  get desc() { return t("models.sectionDesc"); },
  fill: true,   // 本页是铺满可用高度的面板(见 openSettings), 不整页滚动
  async mount(body) {
    const my = ++mountSeq;
    body.innerHTML = `<div class="mp-card">
        <nav class="mp-nav" id="mp-nav" aria-label="${t("models.navAria")}"></nav>
        <div class="mp-detail" id="mp-detail"></div>
      </div>`;
    await refresh();
    if (my !== mountSeq) return;
    if (!S.active.provider && S.active.base_url) {
      // 旧配置(只有一份平铺连接): 第一次打开新版设置页, 先把它归到地址对应的那家名下
      const target = findPresetByBase(S.active.base_url)?.id || "custom";
      await call("/llm/providers/import", { method: "POST", body: JSON.stringify({ id: target }) });
      await refresh();
      if (my !== mountSeq) return;
    }
    if (!sel) sel = { kind: "provider", id: activeId() || PROVIDER_CATALOG[0].id };
    paint({ nav: true, top: true });
  },
};

/* ---------- 渲染 ---------- */
function paint({ nav = false, top = false } = {}) {
  if (nav) renderNav();
  const el = $("#mp-detail"), y = el.scrollTop;
  if (sel.kind === "provider") renderProvider(sel.id);
  else if (sel.kind === "embedding") renderEmbedding();
  else renderGeneral();
  el.scrollTop = top ? 0 : y;   // 操作之后留在原来的位置, 只有换页才回顶
}

function navBtn(id, name, entry, status) {
  const on = sel.kind === "provider" && sel.id === id;
  return `<button type="button" class="mp-item${on ? " sel" : ""}" data-id="${esc(id)}" aria-pressed="${on}" title="${esc(name)}">
      <span class="mp-logo">${logoHtml(entry)}</span><span class="mp-name">${esc(name)}</span>
      ${status === "active" ? `<span class="mp-use">${t("models.inUse")}</span>` : ""}
      <i class="mp-dot" data-status="${status === "off" ? "off" : "ready"}" aria-hidden="true"></i>
    </button>`;
}

function renderNav() {
  const groups = ["cn", "intl", "local"].map(region => `
    <div class="mp-group"><h4>${t(REGION_LABEL[region])}</h4>${PROVIDER_CATALOG.filter(p => p.region === region)
      .map(p => navBtn(p.id, p.name, p, statusOf(p.id))).join("")}</div>`).join("") + `
    <div class="mp-group"><h4>${t("models.groupCustom")}</h4>${S.providers.filter(p => !findPreset(p.id))
      .map(p => navBtn(p.id, p.name || t("models.otherCompat"), entryOf(p.id), statusOf(p.id))).join("")}
      <button type="button" class="mp-item mp-add-provider" id="mp-add-provider" title="${t("models.addCustomHint")}">
        <span class="mp-logo"><svg class="ic" aria-hidden="true"><use href="#i-plus"/></svg></span><span class="mp-name">${t("models.addCustom")}</span>
      </button></div>`;
  const misc = (kind, icon, label, dot) => `
    <button type="button" class="mp-item${sel.kind === kind ? " sel" : ""}" data-misc="${kind}" aria-pressed="${sel.kind === kind}">
      <span class="mp-logo"><svg class="ic" aria-hidden="true"><use href="#i-${icon}"/></svg></span><span class="mp-name">${label}</span>
      ${dot ? `<i class="mp-dot" data-status="${dot}" aria-hidden="true"></i>` : ""}
    </button>`;
  $("#mp-nav").innerHTML = `<div class="mp-nav-scroll">${groups}</div>
    <div class="mp-group mp-group-fixed">${misc("general", "layers", t("models.general"))}
      ${misc("embedding", "spark", t("models.embedding"), S.embedding.enabled && S.embedding.model ? "ready" : "off")}</div>`;
  $("#mp-nav").querySelectorAll(".mp-item[data-id]").forEach(b => {
    b.onclick = () => switchTo({ kind: "provider", id: b.dataset.id });
  });
  $("#mp-nav").querySelectorAll(".mp-item[data-misc]").forEach(b => {
    b.onclick = () => switchTo({ kind: b.dataset.misc });
  });
  $("#mp-add-provider").onclick = addCustom;
}

async function switchTo(next) {
  if (sel.kind === next.kind && sel.id === next.id) return;
  // 连接表单里有没保存的密钥/地址: 换页前先存掉, 别让刚敲的东西白白丢掉
  if (sel.kind === "provider" && isDirty()) {
    try { await persistConnection(); }
    catch (e) { toast(`✗ ${t("models.saveStay", { msg: e.message })}`, "no"); return; }
  }
  sel = next;
  paint({ nav: true, top: true });
}

/* 标签在上、输入在下的字段 */
const text = (label, id, value, placeholder = "") =>
  `<label class="mp-label" for="${id}">${label}</label>
   <input id="${id}" class="mp-input" value="${esc(value ?? "")}" placeholder="${esc(placeholder)}" autocomplete="off" spellcheck="false">`;

function renderProvider(id) {
  const el = $("#mp-detail"), e = entryOf(id), p = prof(id);
  const url = p?.base_url ?? e.base ?? "";
  const isActive = id === activeId();
  const local = e.noKey || !keyRequired(url);
  base = { key: "", base: url, name: p?.name || "" };
  revealed = "";
  el.innerHTML = `
    <div class="mp-head">
      <span class="mp-logo lg">${logoHtml(e, " lg")}</span>
      <h3>${esc(e.name)}</h3>
      ${isActive ? `<span class="mp-state on">${t("models.inUse")}</span>` : `<span class="mp-state">${t("models.notEnabled")}</span>`}
      ${e.custom ? `<button type="button" class="btn ghost small mp-del" id="mp-del-provider" title="${t("models.delProviderHint")}">${t("common.delete")}</button>` : ""}
    </div>

    <section class="mp-sec">
      ${e.custom ? text(t("models.nameLabel"), "mp-name", base.name, t("models.namePlaceholder")) : ""}
      <div class="mp-label-row">
        <label class="mp-label" for="mp-key">API Key</label>
        ${e.keyUrl ? `<a class="mp-link" href="${esc(e.keyUrl)}" target="_blank" rel="noopener">${t("models.getKey")}</a>` : ""}
      </div>
      <span class="key-wrap">
        <input type="password" id="mp-key" class="mp-input mono" autocomplete="off" spellcheck="false"
          placeholder="${p?.api_key_set ? t("models.keySaved") : local ? t("models.keyLocalHint") : t("models.keyPaste")}">
        <button type="button" class="key-eye" id="mp-eye" title="${t("models.keyToggle")}" aria-label="${t("models.keyToggle")}">${ic("eye")}</button>
      </span>
      ${text(t("models.baseLabel"), "mp-base", base.base, "https://api.example.com/v1")}
      <div class="mp-actions">
        <button type="button" class="btn ghost small" id="mp-test">${t("models.testBtn")}</button>
        <span id="mp-test-out" class="small muted" aria-live="polite"></span>
        <button type="button" class="btn primary small" id="mp-save" disabled>${t("common.save")}</button>
      </div>
      <p class="mp-help">${p
        ? (isActive ? t("models.helpActive") : t("models.helpSaved"))
        : t("models.helpPreset")}</p>
    </section>

    <section class="mp-sec">
      <div class="mp-label-row">
        <span class="mp-label">${t("models.title")}<span class="mp-hint">${t("models.modelsHint")}</span></span>
        <span class="mp-ops">
          <button type="button" class="btn ghost small" id="mp-fetch" title="${t("models.fetchHint")}">${ic("refresh")}${t("models.fetchBtn")}</button>
          <button type="button" class="btn ghost small" id="mp-add">${ic("plus")}${t("models.addModel")}</button>
        </span>
      </div>
      <div class="mp-models" id="mp-models"></div>
      <div class="mp-add-row" id="mp-add-row" hidden>
        <input id="mp-new-model" class="mp-input mono" placeholder="${t("models.modelIdPlaceholder")}" autocomplete="off" spellcheck="false" aria-label="${t("models.newModelAria")}">
        <button type="button" class="btn small" id="mp-new-ok">${t("models.add")}</button>
      </div>
    </section>`;
  paintModels();

  for (const input of el.querySelectorAll("#mp-key, #mp-base, #mp-name")) {
    input.addEventListener("input", syncDirty);
    input.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && isDirty()) { ev.preventDefault(); saveConnection(); }
    });
  }
  $("#mp-save").onclick = saveConnection;
  $("#mp-eye").onclick = async () => {
    const inp = $("#mp-key"), show = inp.type === "password";
    inp.type = show ? "text" : "password";
    $("#mp-eye").innerHTML = `<svg class="ic" aria-hidden="true"><use href="#i-eye${show ? "-off" : ""}"/></svg>`;
    if (show && !inp.value && prof(id)?.api_key_set) {
      try {
        const r = await call(`/config/secret?field=${encodeURIComponent(`llm.providers.${id}.api_key`)}`);
        if (!inp.value) { revealed = r.value || ""; inp.value = revealed; syncDirty(); }
      } catch { /* 取不到原文就保持密文 */ }
    }
  };
  $("#mp-test").onclick = () => run($("#mp-test"), async () => {
    const out = $("#mp-test-out");
    const m = prof(id)?.model || modelList(id)[0] || "";
    out.textContent = t("models.testing", { m }); out.className = "small muted";
    // 测的是表单当前值(可以先测再存); 密钥留空时后端用这家已保存的
    const r = await call(`/llm/providers/${id}/test`, { method: "POST", body: JSON.stringify({
      model: m, base_url: $("#mp-base").value.trim(), api_key: $("#mp-key").value.trim() }) });
    if (r.ok) { out.textContent = t("models.testOkReply", { reply: r.reply }); out.className = "small tag-ok"; }
    else { out.textContent = t("models.testFailReply", { error: r.error }); out.className = "small tag-no"; }
  });
  $("#mp-fetch").onclick = () => run($("#mp-fetch"), fetchModels);
  $("#mp-add").onclick = () => { $("#mp-add-row").hidden = false; $("#mp-new-model").focus(); };
  $("#mp-new-ok").onclick = submitNewModel;
  $("#mp-new-model").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); submitNewModel(); }
    else if (ev.key === "Escape") { $("#mp-add-row").hidden = true; }
  });
  $("#mp-del-provider")?.addEventListener("click", removeCustom);
}

/* 没保存的修改: 连接表单里任何一格与打开时不同 */
function isDirty() {
  if (sel?.kind !== "provider") return false;
  const v = id => $("#" + id)?.value.trim() ?? "";
  return v("mp-key") !== base.key || v("mp-base") !== base.base || v("mp-name") !== base.name;
}
function syncDirty() { $("#mp-save").disabled = !isDirty(); }

/* 把连接表单存进这家的档案. 头一回保存时把常见模型一并记成这家的清单 */
async function persistConnection() {
  const id = sel.id, e = entryOf(id), p = prof(id);
  const url = $("#mp-base").value.trim();
  if (!url) throw new Error(t("models.baseRequired"));
  const patch = { base_url: url };
  const key = $("#mp-key").value.trim();
  if (key && key !== revealed) patch.api_key = key;   // 点眼睛看过的原密钥不算改过
  if (e.custom) patch.name = $("#mp-name").value.trim() || t("models.otherCompat");
  if (!p) patch.models = modelList(id);
  await saveProfile(id, patch);
}

async function saveConnection() {
  await run($("#mp-save"), async () => {
    await persistConnection();
    paint({ nav: true });
    toast(t("models.saved"), "ok");
  });
}

/* ---------- 模型列表 ---------- */
function rowHtml(m, inUse) {
  return `<div class="model-row${inUse ? " active" : ""}" data-m="${esc(m)}" tabindex="0" title="${t("models.useModelTitle", { m: esc(m) })}">
      <span class="mid">${esc(m)}</span>
      ${inUse ? `<span class="tag-ok small">✓ ${t("models.inUse")}</span>` : ""}
      <span class="m-ops">
        <button type="button" class="m-act" data-op="test" title="${t("models.testRowTitle")}" aria-label="${t("models.testRowAria", { m: esc(m) })}">${ic("spark")}</button>
        <button type="button" class="m-act" data-op="edit" title="${t("models.editModelIdTitle")}" aria-label="${t("models.editRowAria", { m: esc(m) })}">${ic("pen")}</button>
        <button type="button" class="m-act del" data-op="del" title="${t("models.removeRowTitle")}" aria-label="${t("models.removeRowAria", { m: esc(m) })}">${ic("trash")}</button>
      </span>
    </div>`;
}

function paintModels() {
  const id = sel.id, box = $("#mp-models");
  const list = modelList(id), on = id === activeId();
  box.innerHTML = list.length
    ? list.map(m => rowHtml(m, on && m === S.active.model)).join("")
    : `<div class="model-empty">${entryOf(id).noKey
        ? t("models.emptyLocalHint")
        : t("models.emptyHint")}</div>`;
  bindRows(list);
}

function bindRows(list) {
  const id = sel.id;
  let from = null;   // 拖动排序的起点
  const clearMarks = () => $("#mp-models").querySelectorAll(".model-row")
    .forEach(r => r.classList.remove("drop-before", "drop-after"));

  $("#mp-models").querySelectorAll(".model-row").forEach((row, i) => {
    const m = row.dataset.m;
    row.onclick = (ev) => {
      if (ev.target.closest("button,input") || row.classList.contains("editing")) return;
      run(null, () => useModel(m));
    };
    row.onkeydown = (ev) => {
      if (ev.target !== row || (ev.key !== "Enter" && ev.key !== " ")) return;
      ev.preventDefault();
      run(null, () => useModel(m));
    };
    row.querySelectorAll(".m-act").forEach(b => {
      b.onclick = (ev) => {
        ev.stopPropagation();
        if (b.dataset.op === "test") run(b, () => testModel(m, b));
        else if (b.dataset.op === "edit") editRow(row, m);
        else run(b, () => removeModel(m));
      };
    });
    // 拖动排序: 按下才置 draggable, 行内按钮不触发; 落点用上下沿细线提示
    row.addEventListener("mousedown", (ev) => {
      row.draggable = !ev.target.closest("button,input") && !row.classList.contains("editing");
    });
    row.addEventListener("dragstart", (ev) => {
      from = i; row.classList.add("dragging");
      ev.dataTransfer.effectAllowed = "move";
    });
    row.addEventListener("dragend", () => {
      row.classList.remove("dragging"); row.draggable = false; from = null; clearMarks();
    });
    row.addEventListener("dragover", (ev) => {
      if (from === null || from === i) return;
      ev.preventDefault();
      const r = row.getBoundingClientRect();
      const before = ev.clientY < r.top + r.height / 2;
      row.classList.toggle("drop-before", before);
      row.classList.toggle("drop-after", !before);
    });
    row.addEventListener("dragleave", () => row.classList.remove("drop-before", "drop-after"));
    row.addEventListener("drop", async (ev) => {
      ev.preventDefault(); ev.stopPropagation();
      const start = from;
      from = null; clearMarks();
      if (start === null) return;
      const r = row.getBoundingClientRect();
      let to = ev.clientY < r.top + r.height / 2 ? i : i + 1;
      if (start === to || start + 1 === to) return;
      if (start < to) to -= 1;
      const next = [...list];
      const [moved] = next.splice(start, 1);
      next.splice(to, 0, moved);
      await run(null, () => patchModels(next));
    });
  });
}

async function patchModels(next, extra = {}) {
  if (!prof(sel.id)) throw new Error(t("models.saveFirst"));
  await saveProfile(sel.id, { models: next, ...extra });
  paint({ nav: true });
}

/* 启用某一家的某个模型: 以后对话都走这家 */
async function useModel(m) {
  const id = sel.id;
  if (isDirty()) await persistConnection();   // 刚敲的密钥还没存: 先存再切
  const r = await call(`/llm/providers/${id}/activate`, { method: "POST", body: JSON.stringify({ model: m }) });
  absorb(r);
  toast(t("models.switched", { name: entryOf(id).name, m }), "ok");
  paint({ nav: true });
}

async function testModel(m, btn) {
  const out = $("#mp-test-out"), id = sel.id;
  btn.classList.add("spin");
  out.textContent = t("models.testing", { m }); out.className = "small muted";
  try {
    const r = await call(`/llm/providers/${id}/test`, { method: "POST", body: JSON.stringify({
      model: m, base_url: $("#mp-base").value.trim(), api_key: $("#mp-key").value.trim() }) });
    if (r.ok) { out.textContent = t("models.testOkModelReply", { m, reply: r.reply }); out.className = "small tag-ok"; }
    else { out.textContent = t("models.testFailModelReply", { m, error: r.error }); out.className = "small tag-no"; }
  } finally { btn.classList.remove("spin"); }
}

/* 向服务商拉取此刻的模型清单, 只追加列表里还没有的 */
async function fetchModels() {
  const id = sel.id;
  if (isDirty()) await persistConnection();   // 先把表单存下来, 后端按这家档案里的地址和密钥去拉
  const r = await call("/llm/discover", { method: "POST", body: JSON.stringify({ provider_id: id }) });
  if (!r.ok) throw new Error(r.error);
  const have = modelList(id);
  const fresh = r.models.filter(x => !have.includes(x));
  if (fresh.length) await saveProfile(id, { models: [...have, ...fresh] });
  toast(fresh.length ? t("models.addedModels", { n: fresh.length }) : t("models.listUpToDate"), "ok");
  paint({ nav: true });
}

async function submitNewModel() {
  const inp = $("#mp-new-model"), row = $("#mp-add-row");
  const m = inp.value.trim();
  if (!m) { row.hidden = true; return; }   // 空着回车 = 收起输入行
  await run($("#mp-new-ok"), async () => {
    if (modelList(sel.id).includes(m)) throw new Error(t("models.dupeModel", { m }));
    await patchModels([...modelList(sel.id), m]);
    inp.value = "";
    row.hidden = true;
  });
}

async function removeModel(m) {
  const p = prof(sel.id), next = modelList(sel.id).filter(x => x !== m);
  // 移除的是这家选中的模型: 顺延到列表里的下一个
  await patchModels(next, p.model === m && next.length ? { model: next[0] } : {});
}

/* 就地改模型 ID: 回车保存, Esc 还原 */
function editRow(row, old) {
  const list = modelList(sel.id), p = prof(sel.id);
  row.classList.add("editing");
  const mid = row.querySelector(".mid");
  mid.innerHTML = `<input class="m-edit mono" value="${esc(old)}" aria-label="${t("models.newModelAria")}" autocomplete="off" spellcheck="false">`;
  const inp = mid.querySelector("input");
  inp.focus(); inp.select();
  let done = false;
  const finish = (commit) => {
    if (done) return;
    done = true;
    const next = inp.value.trim();
    if (!commit || !next || next === old) { paintModels(); return; }
    run(null, async () => {
      if (list.includes(next)) throw new Error(t("models.dupeModel", { m: next }));
      await patchModels(list.map(x => x === old ? next : x), p.model === old ? { model: next } : {});
    });
  };
  inp.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") { ev.preventDefault(); finish(true); }
    else if (ev.key === "Escape") { ev.preventDefault(); finish(false); }
  });
  inp.addEventListener("blur", () => finish(false));
}

/* ---------- 自定义供应商 ---------- */
async function addCustom() {
  const name = await promptBox({
    title: t("models.addCustomPromptTitle"),
    body: t("models.addCustomPromptBody"),
    value: "",
  });
  if (name === null) return;
  const id = `custom-${Date.now().toString(36)}`;
  await run($("#mp-add-provider"), async () => {
    await saveProfile(id, { name: name.trim() || t("models.otherCompat") });
    sel = { kind: "provider", id };
    paint({ nav: true, top: true });
  });
}

async function removeCustom() {
  const id = sel.id;
  if (!(await confirmBox({
    title: t("models.delProviderTitle", { name: entryOf(id).name }),
    body: t("models.delProviderBody"),
    ok: t("common.delete"), danger: true,
  }))) return;
  await run($("#mp-del-provider"), async () => {
    absorb(await call(`/llm/providers/${id}`, { method: "DELETE" }));   // 回执带新版本号: 别漏
    S.providers = S.providers.filter(p => p.id !== id);
    sel = { kind: "provider", id: activeId() || PROVIDER_CATALOG[0].id };
    paint({ nav: true, top: true });
  });
}

/* 思考档位: 下拉而非自由输入.
   以前是 <input list=datalist> —— 长得像下拉(带箭头)却又让随便打字, 原生列表还不可控、
   会溢出盖住说明文字. 档位本就是有限集合, 用真 select.
   levels 不传 = 用当前供应商端点认的档位(GLM 只认 low/high/max, 其余多一个 medium);
   已存的值若不在表里(手改过配置)也补进去, 免得 select 静默显示成第一项. */
const LEVEL_LABEL = {
  "": "models.levelDefault",
  minimal: "models.levelMinimal",
  low: "models.levelLow",
  medium: "models.levelMedium",
  high: "models.levelHigh",
  max: "models.levelMax",
};

/* 内部调用是后台任务, 不该被"主对话那家"的档位表限制 —— minimal 是省钱的常用选择,
   而方舟的对话档位表里没有它. 这里给全量档位, 端点不认时网关会自己降级.
   off 与空串在网关里等价(normalize 都收敛成"不发"), 只留空串一项免得列表里两个同义项. */
const ALL_LEVELS = ["", "minimal", "low", "medium", "high", "max"];

function levelOptions(current, levels) {
  const base = levels || prof(activeId())?.levels || ["", "low", "medium", "high", "max"];
  const all = [...base];
  const v = (current || "").trim();
  if (v && !all.includes(v)) all.push(v);   // 手改过的值: 原样保留, 不悄悄换成别的档
  return all.map(lv => `<option value="${esc(lv)}"${lv === v ? " selected" : ""}>${
    esc(t(LEVEL_LABEL[lv] || lv))}</option>`).join("");
}

/* 看图模型: 同样是有限集合 —— 当前启用那家的已存模型, 用真 select(与思考档位同规,
   input+datalist 看着像下拉却要手输). 空 = 用主模型; 已存的值若不在清单里
   (换过供应商/手改过配置)也补进选项, 免得 select 静默换成别的. */
function visionOptions(current) {
  const v = (current || "").trim();
  const all = [...modelList(activeId())];
  if (v && !all.includes(v)) all.push(v);
  return `<option value=""${v ? "" : " selected"}>${esc(t("models.visionPlaceholder"))}</option>` +
    all.map(m => `<option value="${esc(m)}"${m === v ? " selected" : ""}>${esc(m)}</option>`).join("");
}

function renderGeneral() {
  const el = $("#mp-detail");
  const cur = activeId(), p = cur ? prof(cur) : null;
  // 这一页只管"新会话的默认值"; 单个对话里换模型去输入框上方的选择器(不动全局)
  const now = cur
    ? `<div class="mp-now"><span class="mp-logo">${logoHtml(entryOf(cur))}</span>
         <span class="mp-now-name">${esc(entryOf(cur).name)}</span>
         <span class="mp-now-model mono">${esc(S.active.model || "—")}</span></div>`
    : `<p class="mp-help">${t("models.defaultNone")}</p>`;
  // 对话参数(T63 从人设页归位): 温度配置可能没写或被手改出量程, 夹回滑杆量程再显示
  const clamp = (v, lo, hi, d) => Math.min(hi, Math.max(lo, Number.isFinite(Number(v)) ? Number(v) : d));
  const temp = clamp(S.llm.temperature, 0, 1, 0.7);
  const history = clamp(S.llm.max_history, 1, 200, 20);
  el.innerHTML = `
    <div class="mp-head"><span class="mp-logo lg"><svg class="ic" aria-hidden="true"><use href="#i-layers"/></svg></span><h3>${t("models.general")}</h3></div>
    <section class="mp-sec">
      <label class="mp-label">${t("models.defaultModel")}</label>
      ${now}
      <p class="mp-help">${t("models.defaultModelHelp")}</p>
      <label class="mp-label" for="mp-thinking">${t("models.thinkingDefault")}</label>
      <select id="mp-thinking" class="mp-input mp-select">${levelOptions(S.llm.thinking)}</select>
      <p class="mp-help">${t("models.thinkingDefaultHelp")}</p>
      <label class="mp-label" for="mp-vision">${t("models.visionModel")}</label>
      <select id="mp-vision" class="mp-input mp-select">${visionOptions(S.llm.vision_model)}</select>
      <p class="mp-help">${t("models.visionHelp")}</p>
      <label class="mp-label" for="mp-temperature">${t("models.temperature")}<b class="mono" id="mp-temperature-out" style="margin-left:8px">${temp.toFixed(2)}</b></label>
      <input id="mp-temperature" class="mp-range" type="range" min="0" max="1" step="0.01" value="${temp}">
      <label class="mp-label" for="mp-history" style="margin-top:10px">${t("models.maxHistory")}</label>
      <input id="mp-history" class="mp-input" type="number" min="1" max="200" value="${history}">
      <p class="mp-help">${t("models.chatParamsHelp")}</p>
      <details class="mp-adv">
        <summary>${t("models.advanced")}</summary>
        <label class="mp-label" for="mp-utility">${t("models.thinkingInternal")}</label>
        <select id="mp-utility" class="mp-input mp-select">${levelOptions(S.llm.utility_thinking, ALL_LEVELS)}</select>
        <p class="mp-help">${t("models.thinkingInternalHelp")}</p>
      </details>
      <div class="mp-actions"><span style="flex:1"></span>
        <button type="button" class="btn primary small" id="mp-general-save">${t("common.save")}</button></div>
    </section>`;
  const range = $("#mp-temperature");
  range.oninput = () => { $("#mp-temperature-out").textContent = Number(range.value).toFixed(2); };
  $("#mp-general-save").onclick = () => run($("#mp-general-save"), async () => {
    // 提交前夹回量程: 与滑杆量程一致, 手改出界的配置值(1.2 / 0 / 500)不被一次保存悄悄改写
    await putGlobal({ llm: {
      thinking: $("#mp-thinking").value,
      utility_thinking: $("#mp-utility").value,
      temperature: clamp(range.value, 0, 1, 0.7),
      max_history: clamp($("#mp-history").value, 1, 200, 20),
      vision_model: $("#mp-vision").value.trim(),
    } });
    toast(t("models.saved"), "ok");
  });
}

function renderEmbedding() {
  const el = $("#mp-detail"), e = S.embedding;
  el.innerHTML = `
    <div class="mp-head"><span class="mp-logo lg"><svg class="ic" aria-hidden="true"><use href="#i-spark"/></svg></span><h3>${t("models.embedding")}</h3></div>
    <section class="mp-sec">
      <label class="mp-check"><input type="checkbox" id="mp-emb-on" ${e.enabled ? "checked" : ""}>${t("models.embEnable")}</label>
      <p class="mp-help">${t("models.embHelp")}</p>
      ${text(t("models.embModel"), "mp-emb-model", e.model, t("models.embModelPlaceholder"))}
      ${text(t("models.baseShortLabel"), "mp-emb-base", e.base_url, t("models.embBasePlaceholder"))}
      <label class="mp-label" for="mp-emb-key">API Key</label>
      <input type="password" id="mp-emb-key" class="mp-input mono" autocomplete="off" spellcheck="false"
        placeholder="${e.api_key_set ? t("models.embKeySaved") : t("models.embKeyPlaceholder")}">
      <div class="mp-actions"><span style="flex:1"></span>
        <button type="button" class="btn primary small" id="mp-emb-save">${t("common.save")}</button></div>
    </section>`;
  $("#mp-emb-save").onclick = () => run($("#mp-emb-save"), async () => {
    const embedding = { enabled: $("#mp-emb-on").checked, model: $("#mp-emb-model").value.trim(),
                         base_url: $("#mp-emb-base").value.trim() };
    const key = $("#mp-emb-key").value.trim();
    if (key) embedding.api_key = key;   // 留空 = 不修改
    await putGlobal({ embedding });
    toast(t("models.saved"), "ok");
  });
}
