// 设置 →「模型」页的端到端验证: 无头 Chrome(独立临时配置目录) + 真实鼠标键盘事件,
// 每一步都用后端接口核对实际状态。单元测试够不着的东西靠它: 布局是否铺满/溢出、
// 点击落在哪、接口回执有没有被页面正确吸收、手机宽度下控件够不够得着。
// 另测侧栏会话行(T47): 悬停/聚焦不改布局、标题跑马灯、双击重命名、右键菜单、删除确认。
//
// 隔离: 自己重置一份临时配置(模拟"旧版只有一份平铺连接")和临时数据目录, 在 8399 端口拉起
// 一个独立的 Echo 实例, 另在本进程内起一个假的 OpenAI 兼容服务(8398) —— 全程不碰真实配置和数据。
//
// 用法(仓库根): node tools/e2e_models.mjs [--only-mobile]
//   --only-mobile  只跑「旧配置归档 + 深色/手机布局」两段, 排查布局问题时省时间
//   环境变量 CHROME_PATH 可指定浏览器(默认找 Chrome 的常见安装位置, 找不到再试 Edge)
// 截图落在 <系统临时目录>/echo-shots/。目前只支持 Windows(收进程用 taskkill)。
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("..", import.meta.url));   // 仓库根
const CHROME = process.env.CHROME_PATH || [
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
].find(existsSync);
if (!CHROME) throw new Error("找不到 Chrome/Edge: 用环境变量 CHROME_PATH 指定浏览器路径");
const PORT = 9377;                                // 无头浏览器的调试端口
const ECHO_PORT = 8399;                           // 隔离的 Echo 实例
const MOCK_PORT = 8398;                           // 本进程内的假 OpenAI 服务
const BASE = `http://127.0.0.1:${ECHO_PORT}`;
const MOCK = `http://127.0.0.1:${MOCK_PORT}/v1`;
const OUT = join(tmpdir(), "echo-shots");
const ONLY_MOBILE = process.argv.includes("--only-mobile");
mkdirSync(OUT, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const j = (x) => JSON.stringify(x);
const get = (path) => fetch(BASE + path).then((r) => r.json());

// ---- 假的 OpenAI 兼容服务: 只认空密钥(本机端点, 客户端会发 Bearer empty)或 mock-key-123, 其余一律 401 ----
const GOOD_KEYS = new Set(["", "empty", "mock-key-123"]);
const mock = createServer((req, res) => {
  const key = (req.headers.authorization || "").replace(/^Bearer /, "");
  const send = (code, obj) => { res.writeHead(code, { "content-type": "application/json" }); res.end(JSON.stringify(obj)); };
  const deny = () => send(401, { error: { message: "Invalid API key (mock)", type: "invalid_request_error" } });
  if (req.url === "/v1/models")
    return GOOD_KEYS.has(key) ? send(200, { object: "list", data: ["mock-c", "mock-a", "mock-b"].map(id => ({ id, object: "model" })) }) : deny();
  if (req.url === "/v1/chat/completions" && req.method === "POST") {
    let body = "";
    req.on("data", c => { body += c; });
    return req.on("end", () => {
      if (!GOOD_KEYS.has(key)) return deny();
      send(200, { id: "cmpl-mock", object: "chat.completion", created: 1, model: JSON.parse(body || "{}").model,
        choices: [{ index: 0, message: { role: "assistant", content: "在的" }, finish_reason: "stop" }],
        usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 } });
    });
  }
  send(404, { error: { message: "not found" } });
});
await new Promise((r) => mock.listen(MOCK_PORT, "127.0.0.1", r));

// ---- 隔离的 Echo 实例: 临时配置 + 临时数据目录 ----
const E2E_DIR = join(tmpdir(), "echo-e2e");
const CONFIG = join(E2E_DIR, "config.yaml");
rmSync(join(E2E_DIR, "data"), { recursive: true, force: true });
mkdirSync(join(E2E_DIR, "data"), { recursive: true });
writeFileSync(CONFIG, `# E2E 临时配置: 模拟"旧版只有一份平铺连接"的状态, 与真实配置无关
llm:
  base_url: https://open.bigmodel.cn/api/paas/v4
  api_key: e2e-legacy-key
  model: glm-5.3-flash
  saved_models:
  - glm-5.3-flash
  - glm-4.6
  - deepseek-chat
  thinking: low
  utility_thinking: low
embedding:
  enabled: false
  base_url: ''
  api_key: ''
  model: ''
  dim: 1024
storage:
  data_dir: ${join(E2E_DIR, "data").replace(/\\/g, "/")}
triggers: []
`, "utf8");
const echo = spawn("uv", ["run", "python", "main.py", "--config", CONFIG, "--port", String(ECHO_PORT)],
  { cwd: ROOT, stdio: "ignore", shell: true });
const killTree = (proc) => { try { if (proc?.pid) spawnSync("taskkill", ["/pid", String(proc.pid), "/T", "/F"], { stdio: "ignore" }); } catch { /* 已退出 */ } };

// 服务就绪检查
for (const [url, name] of [[BASE + "/", "Echo " + ECHO_PORT], [`http://127.0.0.1:${MOCK_PORT}/v1/models`, "mock " + MOCK_PORT]]) {
  let ok = false;
  for (let i = 0; i < 80 && !ok; i++) { try { ok = (await fetch(url)).ok; } catch { /* 还没起来 */ } if (!ok) await sleep(500); }
  if (!ok) { killTree(echo); mock.close(); throw new Error(name + " 没就绪"); }
}

const profile = mkdtempSync(join(tmpdir(), "echo-e2e-profile-"));
const chrome = spawn(CHROME, [
  "--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`,
  "--window-size=1200,900", "--force-device-scale-factor=1",
  "--no-first-run", "--no-default-browser-check", "--disable-extensions", "about:blank",
], { stdio: "ignore" });

let ws;
let send, evaluate;   // 定义在 try 外: 失败时 catch 里还要用它们取现场
const problems = [];
const facts = {};
try {
  let page;
  for (let i = 0; i < 60 && !page; i++) {
    try { page = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find((t) => t.type === "page"); }
    catch { /* devtools 还没起来 */ }
    if (!page) await sleep(250);
  }
  if (!page) throw new Error("devtools 没就绪");
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener("open", r));
  let seq = 0;
  const pending = new Map();
  ws.addEventListener("message", (ev) => {
    const m = JSON.parse(ev.data);
    if (m.method === "Runtime.exceptionThrown")
      problems.push("JS 异常: " + (m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text).slice(0, 400));
    if (m.method === "Log.entryAdded" && m.params.entry.level === "error")
      problems.push("控制台错误: " + String(m.params.entry.text).slice(0, 200) + " " + (m.params.entry.url || ""));
    if (m.id && pending.has(m.id)) {
      const { res, rej } = pending.get(m.id);
      pending.delete(m.id);
      m.error ? rej(new Error(m.error.message)) : res(m.result);
    }
  });
  send = async (method, params = {}) => {
    for (let attempt = 0; ; attempt++) {
      try {
        return await new Promise((res, rej) => { const id = ++seq; pending.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
      } catch (e) {
        if (attempt >= 4 || !/navigated or closed/i.test(String(e.message))) throw e;
        await sleep(400);
      }
    }
  };
  evaluate = async (expression) => {
    const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error("页面脚本出错: " + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
    return r.result.value;
  };
  const waitFor = async (desc, expression, timeout = 8000) => {
    const t0 = Date.now();
    while (Date.now() - t0 < timeout) {
      if (await evaluate(expression)) return;
      await sleep(120);
    }
    throw new Error("等待超时: " + desc);
  };
  const shot = async (name) => {
    const r = await send("Page.captureScreenshot", { format: "png" });
    writeFileSync(join(OUT, name), Buffer.from(r.data, "base64"));
    console.log("  ✓", name);
  };
  const mouse = (type, x, y) => send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: type === "mouseMoved" ? 0 : 1 });
  const rectOf = (sel) => evaluate(`(() => { const el = document.querySelector(${j(sel)}); if (!el) return null;
    el.scrollIntoView({ block: "center", inline: "nearest" });
    const r = el.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height }; })()`);
  const hover = async (sel) => {
    const p = await rectOf(sel);
    if (!p) throw new Error("找不到元素 " + sel);
    await sleep(120);
    // 点在"可视部分"的中点: 横向分类条里被屏幕边缘切掉一半的按钮, 几何中心可能在屏幕外
    const c = await evaluate(`(() => { const r = document.querySelector(${j(sel)}).getBoundingClientRect();
      return { x: (Math.max(r.left, 0) + Math.min(r.right, innerWidth)) / 2,
               y: (Math.max(r.top, 0) + Math.min(r.bottom, innerHeight)) / 2 }; })()`);
    await mouse("mouseMoved", c.x, c.y);
    await sleep(160);
    return c;
  };
  const click = async (sel) => {
    const c = await hover(sel);
    await mouse("mousePressed", c.x, c.y);
    await mouse("mouseReleased", c.x, c.y);
    await sleep(250);
  };
  const ENTER = async () => {
    await send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
    await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
  };
  // 全选后键入(真实键盘事件)
  const fill = async (sel, text) => {
    await click(sel);
    await send("Input.dispatchKeyEvent", { type: "keyDown", key: "a", code: "KeyA", modifiers: 2, windowsVirtualKeyCode: 65 });
    await send("Input.dispatchKeyEvent", { type: "keyUp", key: "a", code: "KeyA", modifiers: 2, windowsVirtualKeyCode: 65 });
    await send("Input.insertText", { text });
    await sleep(150);
  };
  // select 按下拉选项值选(不能用 fill: 选项文案是本地化中文, 键入英文 value 匹配不到)
  const choose = async (sel, value) => {
    await evaluate(`(() => { const el = document.querySelector(${j(sel)});
      el.value = ${j(value)}; el.dispatchEvent(new Event("change", { bubbles: true })); return el.value; })()`);
    await sleep(150);
  };
  const go = async (url) => { await send("Page.navigate", { url }); await sleep(350); await send("Page.reload", { ignoreCache: true }); await sleep(1900); };
  const setStorage = (kv) => evaluate(`(() => { ${Object.entries(kv).map(([k, v]) => `localStorage.setItem(${j(k)}, ${j(v)});`).join("")} return 1; })()`);
  const openModels = async () => {
    await go(BASE + "/#work");
    // 手机宽度(≤960px)下侧栏是收起的抽屉, 设置入口在底部导航栏
    await click(await evaluate(`innerWidth <= 960`) ? '#mobile-tabbar button[data-tab="settings"]' : "#btn-settings");
    await sleep(500);
    await click('.scat[data-cat="model"]');
    await waitFor("模型页渲染", `!!document.querySelector("#mp-nav .mp-item[data-id]")`);
    await sleep(400);
  };
  const nav = (id) => click(`#mp-nav .mp-item[data-id="${id}"]`);
  const rowSel = (m) => `#mp-models .model-row[data-m="${m}"]`;
  const rowTexts = () => evaluate(`[...document.querySelectorAll("#mp-models .model-row")].map(r => r.dataset.m + (r.classList.contains("active") ? "*" : ""))`);
  const ui = (expr) => evaluate(expr);
  const saveIdle = () => waitFor("保存完成(按钮回到禁用)", `document.querySelector("#mp-save")?.disabled === true`);
  const provider = (id) => get("/api/llm/settings").then((s) => s.providers.find((p) => p.id === id) || null);
  const expect = (cond, what) => { if (!cond) throw new Error("断言失败: " + what); console.log("    ✓", what); };

  await send("Page.enable"); await send("Runtime.enable"); await send("Log.enable");
  await send("Page.navigate", { url: BASE + "/" });
  await sleep(1300);
  setStorage({ echo_backend: BASE, "echo-view": "work", "echo-theme": "light", "echo-lang": "zh-CN" });  // T53: 固定界面语言, 断言全依赖中文文案
  problems.length = 0;

  console.log("\n[1] 旧配置归档 + 页面适配");
  await openModels();
  let s0 = await get("/api/llm/settings");
  facts.imported = { active: s0.active.provider, providers: s0.providers.map((p) => `${p.id}:${p.api_key_set}:${p.models.length}`) };
  expect(s0.active.provider === "glm", "旧的平铺连接被归到地址对应的「智谱 GLM」名下并标为使用中");
  const g = s0.providers.find((p) => p.id === "glm");
  expect(g.api_key_set && g.model === "glm-5.3-flash" && g.models.length === 3, "归档带上了原密钥、原模型和原保存列表");
  expect(await ui(`document.querySelector('#mp-nav .mp-item[data-id="glm"] .mp-use')?.textContent === "使用中"`), "导航上智谱 GLM 标着「使用中」");
  facts.layout = await ui(`(() => { const m = document.querySelector("#settings-main"), card = document.querySelector(".mp-card").getBoundingClientRect();
    const navScroll = document.querySelector(".mp-nav-scroll"), det = document.querySelector(".mp-detail");
    return { pageScrolls: m.scrollHeight > m.clientHeight + 1, cardH: Math.round(card.height), cardBottom: Math.round(card.bottom), vh: innerHeight,
      navCols: getComputedStyle(document.querySelector(".mp-card")).gridTemplateColumns,
      navScrolls: navScroll.scrollHeight > navScroll.clientHeight, navScrollH: navScroll.clientHeight, navScrollTotal: navScroll.scrollHeight,
      detailH: Math.round(det.getBoundingClientRect().height), groups: [...document.querySelectorAll(".mp-nav h4")].map(h => h.textContent),
      navItems: document.querySelectorAll("#mp-nav .mp-item[data-id]").length,
      // 文档层面有没有多出可滚动的高度(窗口右侧那根滚动条的来源)
      doc: { scrollH: document.documentElement.scrollHeight, clientH: document.documentElement.clientHeight, innerH: innerHeight, innerW: innerWidth },
      bodyChildren: [...document.body.children].map(el => { const r = el.getBoundingClientRect();
        return (el.id || el.className || el.tagName) + (el.hidden ? "(hidden)" : "") + ":" + Math.round(r.top) + "+" + Math.round(r.height) + "/" + Math.round(el.scrollHeight); }) }; })()`);
  expect(!facts.layout.pageScrolls, "整页不再滚动(内容都收在面板里)");
  expect(facts.layout.cardBottom <= facts.layout.vh + 1 && facts.layout.cardH > 300, "面板铺满到视口底部, 没有被内容撑出屏幕");
  expect(facts.layout.navScrolls, "供应商多时左导航自己滚动");
  await shot("m01_light_glm.png");

if (!ONLY_MOBILE) {
  console.log("\n[2] 预设只填密钥: DeepSeek");
  await nav("deepseek");
  expect(await ui(`document.querySelector("#mp-detail h3").textContent === "DeepSeek" && document.querySelector("#mp-base").value === "https://api.deepseek.com"`), "地址已预填, 用户只需填密钥");
  expect((await rowTexts()).length === 2, "常见模型已预填");
  expect(await ui(`document.querySelector("#mp-save").disabled`), "没改动时保存键是禁用的");
  await fill("#mp-key", "e2e-deepseek-key");
  expect(!(await ui(`document.querySelector("#mp-save").disabled`)), "填了密钥后保存键亮起");
  await click("#mp-save");
  await saveIdle();
  const ds = await provider("deepseek");
  expect(ds?.api_key_set && ds.models.length === 2 && ds.base_url === "https://api.deepseek.com", "保存后这家有了自己的档案(密钥已存, 常见模型一并记下)");
  expect(await ui(`document.querySelector("#mp-key").value === "" && document.querySelector("#mp-key").placeholder === "已保存, 留空不修改"`), "保存后密钥框清空, 提示「留空不修改」");
  expect((await get("/api/llm/settings")).active.provider === "glm", "只是存了另一家的密钥, 正在使用的没变");
  // 增 / 改 / 删
  await click("#mp-add");
  await fill("#mp-new-model", "deepseek-e2e");
  await ENTER();
  await waitFor("新增模型出现", `!!document.querySelector(${j(rowSel("deepseek-e2e"))})`);
  expect((await provider("deepseek")).models.includes("deepseek-e2e"), "添加模型: 立即存进档案");
  await click(`${rowSel("deepseek-e2e")} .m-act[data-op="edit"]`);
  await send("Input.insertText", { text: "deepseek-renamed" });
  await ENTER();
  await waitFor("改名生效", `!document.querySelector(${j(rowSel("deepseek-e2e"))}) && !!document.querySelector(${j(rowSel("deepseek-renamed"))})`);
  expect((await provider("deepseek")).models.includes("deepseek-renamed") && !(await provider("deepseek")).models.includes("deepseek-e2e"), "修改模型 ID: 原名消失, 新名存档");
  await click(`${rowSel("deepseek-renamed")} .m-act[data-op="del"]`);
  await waitFor("删除生效", `!document.querySelector(${j(rowSel("deepseek-renamed"))})`);
  expect((await provider("deepseek")).models.length === 2, "删除模型: 从档案移除");
  // 切换
  await click(rowSel("deepseek-flash"));
  await waitFor("切换完成", `document.querySelector('#mp-nav .mp-item[data-id="deepseek"] .mp-use')?.textContent === "使用中"`);
  let s1 = await get("/api/llm/settings");
  expect(s1.active.provider === "deepseek" && s1.active.model === "deepseek-flash" && s1.active.base_url === "https://api.deepseek.com", "点一行模型: 切换到这家, 运行时连接跟着换");
  expect(await ui(`document.querySelector(${j(rowSel("deepseek-flash"))}).classList.contains("active") && document.querySelector(${j(rowSel("deepseek-flash"))}).textContent.includes("使用中")`), "被选中的那行标「使用中」");
  expect(await get("/api/config").then((c) => c.llm.providers.glm.api_key_set), "切走后智谱那家的密钥还在");
  await shot("m02_light_deepseek.png");

  console.log("\n[3] 其它 OpenAI 兼容(自定义): 添加 → 填地址密钥 → 获取模型 → 切换 → 测试");
  await click("#mp-add-provider");
  await waitFor("命名对话框", `!!document.querySelector(".dialog .dialog-input")`);
  await send("Input.insertText", { text: "本地测试服务" });
  await click(".dialog [data-x=\"ok\"]");
  await waitFor("新条目出现", `[...document.querySelectorAll("#mp-nav .mp-name")].some(n => n.textContent === "本地测试服务")`);
  const customId = await ui(`document.querySelector("#mp-nav .mp-item.sel").dataset.id`);
  facts.customId = customId;
  expect(customId.startsWith("custom-"), "自定义条目建好并选中: " + customId);
  expect((await rowTexts()).length === 0, "自定义条目初始没有模型");
  await fill("#mp-base", MOCK);
  await fill("#mp-key", "mock-key-123");
  await click("#mp-save");
  await saveIdle();
  await click("#mp-fetch");
  await waitFor("拉取到模型", `document.querySelectorAll("#mp-models .model-row").length === 3`, 15000);
  expect(JSON.stringify((await provider(customId)).models) === JSON.stringify(["mock-a", "mock-b", "mock-c"]), "「从服务商获取」拉回清单并按名称排好序存进档案");
  await click(rowSel("mock-a"));
  await waitFor("切换到自定义", `(document.querySelector("#mp-nav .mp-item.sel")||{}).dataset?.id === ${j(customId)} && !!document.querySelector("#mp-nav .mp-item.sel .mp-use")`);
  let s2 = await get("/api/llm/settings");
  expect(s2.active.provider === customId && s2.active.model === "mock-a" && s2.active.base_url === MOCK, "切换到自定义服务");
  await click("#mp-test");
  await waitFor("测试结果", `document.querySelector("#mp-test-out").textContent.includes("连接")`, 15000);
  facts.testOk = await ui(`document.querySelector("#mp-test-out").textContent`);
  expect(facts.testOk.includes("连接成功") && facts.testOk.includes("在的"), "测试连接成功(打到了本机假服务)");
  await shot("m03_light_custom.png");

  console.log("\n[4] 密钥错了要看得出来");
  await fill("#mp-key", "wrong-key");
  await click("#mp-test");
  await waitFor("失败结果", `document.querySelector("#mp-test-out").textContent.includes("连接失败")`, 15000);
  facts.testBad = await ui(`document.querySelector("#mp-test-out").textContent`);
  expect(facts.testBad.includes("401") || /Invalid API key/i.test(facts.testBad), "错误密钥: 明确显示连接失败与原因");
  // 表单里有错密钥没保存就换页: 应被拦下或自动保存 —— 这里先还原再走
  await fill("#mp-key", "mock-key-123");
  await click("#mp-save");
  await saveIdle();

  console.log("\n[5] 本机端点不需要密钥: Ollama");
  await nav("ollama");
  expect(await ui(`document.querySelector("#mp-key").placeholder.includes("本机服务")`), "本机服务: 密钥框提示可留空");
  await fill("#mp-base", MOCK);
  await click("#mp-save");
  await saveIdle();
  await click("#mp-fetch");
  await waitFor("Ollama 拉到模型", `document.querySelectorAll("#mp-models .model-row").length === 3`, 15000);
  await click(rowSel("mock-b"));
  await waitFor("切换到 Ollama", `document.querySelector('#mp-nav .mp-item[data-id="ollama"] .mp-use')?.textContent === "使用中"`);
  let s3 = await get("/api/llm/settings");
  expect(s3.active.provider === "ollama" && s3.active.model === "mock-b" && s3.active.key_required === false, "不填密钥也能启用本机端点");
  expect((await get("/api/settings")).llm.configured === true, "网关认定本机端点已配置好");
  expect((await provider(customId)).api_key_set, "自定义那家的密钥没有被本机端点清掉");

  console.log("\n[6] 删除自定义供应商(需确认)");
  await nav(customId);
  await click("#mp-del-provider");
  await waitFor("确认对话框", `!!document.querySelector('.dialog [data-x="ok"]')`);
  await click(".dialog [data-x=\"cancel\"]");
  expect(!!(await provider(customId)), "点了取消: 没删");
  await click("#mp-del-provider");
  await waitFor("确认对话框", `!!document.querySelector('.dialog [data-x="ok"]')`);
  await click(".dialog [data-x=\"ok\"]");
  await waitFor("删除完成", `!document.querySelector('#mp-nav .mp-item[data-id="${customId}"]')`);
  expect(!(await provider(customId)), "确认后删除, 档案一并清掉");

  console.log("\n[7] 通用设置 / 向量检索");
  await click('#mp-nav .mp-item[data-misc="general"]');
  // 先模拟"配置在别处被改过"(改文件时间戳 → 磁盘版本号变了): 第一次保存应被拒并同步状态, 再点一次成功
  const { utimesSync } = await import("node:fs");
  utimesSync(join(tmpdir(), "echo-e2e", "config.yaml"), new Date(), new Date());
  await choose("#mp-thinking", "medium");
  await click("#mp-general-save");
  await waitFor("冲突提示", `[...document.querySelectorAll("#toast-box .toast")].some(t => t.textContent.includes("请再点一次保存"))`, 8000);
  expect((await get("/api/config")).llm.thinking === "low", "别处改过配置后: 第一次保存被拒, 没有覆盖别人的改动");
  await click("#mp-general-save");
  await sleep(600);
  let c1 = await get("/api/config");
  expect(c1.llm.thinking === "medium" && c1.llm.utility_thinking === "low", "再点一次保存即成功(不用重进页面)");
  // T63 回归(用户反馈「下拉显示又是文字输入」): 看图模型必须是真下拉, 不再用 input+datalist
  const vsel = await ui(`(() => { const el = document.querySelector("#mp-vision");
    return el ? { tag: el.tagName, cls: el.className, opts: [...el.options].map(o => o.value),
      first: el.options[0]?.textContent, dlist: !!document.querySelector("#mp-vision-list") } : null; })()`);
  expect(vsel && vsel.tag === "SELECT" && vsel.cls.includes("mp-select"), "看图模型渲染成真下拉(select)");
  expect(!vsel.dlist, "看图模型不再挂 datalist");
  expect(vsel.opts.join("|") === "|mock-a|mock-b|mock-c", "选项 = 空(用主模型) + 当前这家已存的模型");
  expect(vsel.first === "留空 = 用主模型看图", "空选项文案是「留空 = 用主模型看图」");
  await choose("#mp-vision", "mock-a");
  await click("#mp-general-save");
  await waitFor("看图模型保存生效", `fetch("/api/config").then(r => r.json()).then(c => c.llm.vision_model === "mock-a")`, 8000);
  expect((await get("/api/config")).llm.vision_model === "mock-a", "选中专用看图模型: 保存落盘");
  await choose("#mp-vision", "");
  await click("#mp-general-save");
  await waitFor("看图模型清空生效", `fetch("/api/config").then(r => r.json()).then(c => c.llm.vision_model === "")`, 8000);
  expect((await get("/api/config")).llm.vision_model === "", "选回空: 清空落盘(用主模型)");
  await click('#mp-nav .mp-item[data-misc="embedding"]');
  await click("#mp-emb-on");
  await fill("#mp-emb-model", "text-embedding-mock");
  await click("#mp-emb-save");
  await waitFor("向量检索保存生效", `fetch("/api/config").then(r => r.json()).then(c => c.embedding.enabled === true && c.embedding.model === "text-embedding-mock")`, 8000);
  console.log("    ✓ 向量检索保存生效");
  await shot("m04_light_general_embedding.png");
}

  // ---- 侧栏会话行(T47): 悬停 / 聚焦只换可见性, 不许改布局 ----
  if (!ONLY_MOBILE) {
    console.log("\n[7.5] 侧栏会话行");
    // 标题有长有短; 再把其中几条的 updated_at 拨到几天前, 凑出宽度不同的时间标签("3天" 与 "13天" 差 5px)
    const TITLES = ["有时间思考一下，怎么给打服", "我最近老提什么?", "你是什么模型", "帮我想一下待办，哪些该先做",
      "帮我把个人网页弄好部署到服务器上并且配好域名和证书", "你是什么模型", "你是什么模型",
      "下午得去取快递然后顺路买菜回家做饭", "把系统设计文档做完", "短", "这是一条特别特别特别特别特别长的会话标题用来测试省略", "读一下"];
    const ids = [];
    for (const t of TITLES) {
      const r = await fetch(BASE + "/api/sessions", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ title: t }) });
      ids.push((await r.json()).id);
    }
    // 没有接口能改 updated_at, 只能直接写库(隔离实例的临时库): 只改日期部分, 存储格式原样保留
    const warn = process.emitWarning;
    process.emitWarning = () => {};   // node:sqlite 在 Node 24 仍标实验特性, 导入时会喊一嗓子
    const { DatabaseSync } = await import("node:sqlite");
    process.emitWarning = warn;
    let db = null;
    for (const f of readdirSync(join(E2E_DIR, "data")).filter((n) => n.endsWith(".db"))) {
      const tryDb = new DatabaseSync(join(E2E_DIR, "data", f));
      if (tryDb.prepare("SELECT count(*) AS n FROM sqlite_master WHERE type = 'table' AND name = 'sessions'").get().n) { db = tryDb; break; }
      tryDb.close();
    }
    if (!db) throw new Error("找不到带 sessions 表的数据库");
    const sample = db.prepare("SELECT updated_at FROM sessions WHERE id = ?").get(ids[0]).updated_at;
    const shift = (s, days) => {
      const m = /^(\d{4})-(\d{2})-(\d{2})(.*)$/.exec(String(s));
      const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
      d.setUTCDate(d.getUTCDate() - days);
      const z = (n) => String(n).padStart(2, "0");
      return `${d.getUTCFullYear()}-${z(d.getUTCMonth() + 1)}-${z(d.getUTCDate())}${m[4]}`;
    };
    [[0, 3], [1, 3], [2, 3], [3, 13], [4, 13], [5, 13], [6, 13], [7, 16], [8, 2], [10, 20]]
      .forEach(([i, days]) => db.prepare("UPDATE sessions SET updated_at = ? WHERE id = ?").run(shift(sample, days), ids[i]));
    db.close();

    await go(BASE + "/#work");
    const ROWS = "#session-list .session-item";
    await waitFor("会话行渲染", `document.querySelectorAll(${j(ROWS)}).length >= 12`);
    const rowSnap = (i) => evaluate(`(() => { const r = document.querySelectorAll(${j(ROWS)})[${i}]; if (!r) return null;
      const t = r.querySelector(".t-title"), time = r.querySelector(".t-time"), del = r.querySelector(".t-del");
      return { id: r.dataset.id, h: r.getBoundingClientRect().height, top: r.getBoundingClientRect().top,
        titleW: +t.getBoundingClientRect().width.toFixed(2), timeText: time.textContent,
        timeVis: getComputedStyle(time).visibility, delVis: getComputedStyle(del).visibility,
        nextTop: r.parentElement.nextElementSibling?.querySelector(".session-item")?.getBoundingClientRect().top ?? null }; })()`);
    const center = (i) => evaluate(`(() => { const b = document.querySelectorAll(${j(ROWS)})[${i}].getBoundingClientRect();
      return { x: b.left + 60, y: b.top + b.height / 2 }; })()`);
    const rest = async (i) => { const p = await center(i); await mouse("mouseMoved", p.x, p.y); await sleep(300); };
    const away = async () => { await mouse("mouseMoved", 800, 500); await sleep(250); };

    await away();
    const before = []; for (let i = 0; i < 12; i++) before.push(await rowSnap(i));
    // 列表按 updated_at 倒序: 没拨过的两条在最前, 之后 2天 / 3天×3 / 13天×4 / 16天 / 20天
    expect(before[7].timeText === "13天" && before[7].h === 30, `行高 30px, 第 8 行是 13 天前的长标题(实际 ${before[7].h}px / ${before[7].timeText})`);
    facts.sidebar = { rowH: before[7].h, pitch: before[8].top - before[7].top, timeW: before[7].timeText };
    expect(facts.sidebar.pitch === 32, `行距 32px = 30px 卡片 + 外包 2(实际 ${facts.sidebar.pitch})`);

    // 悬停行正中: 行高、标题宽度、下一行的位置都必须纹丝不动
    await rest(7);
    const hovered = await rowSnap(7);
    expect(hovered.h === before[7].h, `悬停不改行高(${before[7].h} → ${hovered.h})`);
    expect(hovered.titleW === before[7].titleW, `悬停不改标题宽度(${before[7].titleW} → ${hovered.titleW})`);
    expect(hovered.nextTop === before[7].nextTop, `悬停不推移下面的行(top ${before[7].nextTop} → ${hovered.nextTop})`);
    expect(hovered.top === before[7].top, "悬停不挪动自己");
    expect(hovered.delVis === "visible" && hovered.timeVis === "hidden", "悬停: 时间让位、删除钮显形");
    await shot("m07_sidebar_hover.png");
    await away();
    const restored = []; for (let i = 0; i < 12; i++) restored.push(await rowSnap(i));
    expect(JSON.stringify(restored.map((r) => [r.h, r.top, r.titleW])) === JSON.stringify(before.map((r) => [r.h, r.top, r.titleW])), "移开后全部行回到原位");

    // 鼠标停在行底边缘一动不动: 采样 48 帧, 状态必须始终稳定
    const edge = await evaluate(`(() => { const b = document.querySelectorAll(${j(ROWS)})[8].getBoundingClientRect(); return { x: b.left + 60, y: b.bottom - 1.5 }; })()`);
    await mouse("mouseMoved", edge.x, edge.y);
    const trace = await evaluate(`new Promise((res) => { const seen = []; let n = 0; const x = ${edge.x}, y = ${edge.y};
      const tick = () => { n++; const row = document.elementFromPoint(x, y)?.closest("#session-list .session-item");
        seen.push((row ? row.dataset.id : "none") + ":" + row?.getBoundingClientRect().height);
        if (n < 48) requestAnimationFrame(tick); else res(seen); };
      requestAnimationFrame(tick); })`);
    expect(new Set(trace).size === 1 && !trace[0].startsWith("none:"), `停在行底边缘不抖动(48 帧, ${new Set(trace).size} 种状态)`);
    expect(trace[0].endsWith(":" + before[8].h), `边缘悬停时行高仍是 ${before[8].h}(实际 ${trace[0]})`);

    // 键盘聚焦: Tab 到行上, 删除钮同样显形(否则键盘够不着), 行高不变
    await away();
    await evaluate(`document.querySelectorAll(${j(ROWS)})[9].focus()`);
    await sleep(150);
    const focused = await rowSnap(9);
    expect(focused.delVis === "visible" && focused.h === before[9].h, "键盘聚焦: 删除钮显形且行高不变");
    await evaluate(`document.activeElement.blur()`);
    await away();

    // 跑马灯: 被截断的长标题悬停约 1 秒后向左滚; 没被截断的不滚; 移开即复位
    const txOf = (i) => evaluate(`(() => { const t = getComputedStyle(document.querySelectorAll(${j(ROWS)})[${i}].querySelector(".t-in")).transform;
      return t === "none" ? 0 : +t.split(",")[4]; })()`);
    const marqueeOn = (i) => evaluate(`document.querySelectorAll(${j(ROWS)})[${i}].classList.contains("marquee")`);
    // 静止时第二份标题必须藏着(否则短标题的行会显示成「短 短」); 滚动时才露面
    const copyShown = (i) => evaluate(`getComputedStyle(document.querySelectorAll(${j(ROWS)})[${i}].querySelector(".t-copy + .t-copy")).visibility === "visible"`);
    expect(!(await copyShown(1)) && !(await copyShown(7)), "静止时第二份标题不显示");
    await rest(7);
    await sleep(1700);
    const moved = await txOf(7);
    expect(moved < -5, `被截断的标题悬停后已在左移(translateX ${moved.toFixed(1)})`);
    expect((await rowSnap(7)).h === before[7].h, "跑马灯滚动时行高不变");
    expect(await marqueeOn(7), "滚动中带 marquee 类(左缘渐隐)");
    expect(await copyShown(7), "滚动时第二份标题露面(首尾相接)");
    await shot("m08_sidebar_marquee.png");
    await away();
    expect(await txOf(7) === 0 && !(await marqueeOn(7)), "移开后标题复位、停止滚动");
    await rest(1);   // "读一下": 没被截断
    await sleep(1700);
    expect(await txOf(1) === 0, "没被截断的标题不滚");
    await away();

    // 双击行 → 重命名: 改完仍在原位(最后一行, 20 天前), updated_at 不变, 当前会话标题跟着变
    const LAST = "#session-list .sb-group:last-child .sb-row:last-child .session-item";
    const oldTitle = await evaluate(`document.querySelector(${j(LAST)}).querySelector(".t-copy").textContent`);
    const lastId = await evaluate(`document.querySelector(${j(LAST)}).dataset.id`);
    const stampBefore = (await get("/api/sessions")).find((s) => s.id === lastId).updated_at;
    await click(LAST);   // 先切到这个会话: 改名后聊天区标题要跟着变
    await sleep(400);
    const p = await center(11);
    await mouse("mousePressed", p.x, p.y); await mouse("mouseReleased", p.x, p.y);
    await sleep(60);
    await send("Input.dispatchMouseEvent", { type: "mousePressed", x: p.x, y: p.y, button: "left", clickCount: 2 });
    await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: p.x, y: p.y, button: "left", clickCount: 2 });
    await waitFor("重命名对话框", `!!document.querySelector(".dialog-input")`);
    expect(await evaluate(`document.querySelector(".dialog-input").value`) === oldTitle, "双击行弹出重命名框, 预填原标题");
    await fill(".dialog-input", "改过名字的会话");
    await click('.dialog [data-x="ok"]');
    await waitFor("后端已改名", `fetch("/api/sessions").then((r) => r.json()).then((l) => l.some((s) => s.id === ${j(lastId)} && s.title === "改过名字的会话"))`, 8000);
    await waitFor("行标题已更新", `document.querySelector(${j(LAST)})?.querySelector(".t-copy").textContent === "改过名字的会话"`, 8000);
    const renamed = (await get("/api/sessions")).find((s) => s.id === lastId);
    expect(renamed.updated_at === stampBefore, "重命名不动 updated_at");
    expect(await evaluate(`document.querySelector(${j(LAST)}).dataset.id === ${j(lastId)}`), "重命名后会话仍在原位(没被顶到最前)");
    expect(await evaluate(`document.querySelector("#chat-title").textContent`) === "改过名字的会话", "当前会话改名后聊天区标题跟着变");

    // 右键行 → 菜单(重命名 / 删除); Esc 收起
    const rightClick = async (i) => {
      const c = await center(i);
      await send("Input.dispatchMouseEvent", { type: "mousePressed", x: c.x, y: c.y, button: "right", clickCount: 1 });
      await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: c.x, y: c.y, button: "right", clickCount: 1 });
      return c;
    };
    const ESC = async () => {
      await send("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
      await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
    };
    const at = await rightClick(3);
    await waitFor("右键菜单", `!document.querySelector("#session-menu")?.hidden`);
    const menu = await evaluate(`(() => { const m = document.querySelector("#session-menu"); const r = m.getBoundingClientRect();
      return { items: [...m.querySelectorAll("button")].map((b) => b.textContent).join("|"),
        inView: r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight,
        onRow: Math.abs(r.top - ${at.y}) < 40 && Math.abs(r.left - ${at.x}) < 40,
        focused: document.activeElement === m.querySelector("button") }; })()`);
    expect(menu.items === "重命名…|删除" && menu.inView && menu.onRow && menu.focused, `右键菜单: 重命名/删除两项、贴着指针、在窗口内、焦点在第一项(${JSON.stringify(menu)})`);
    await sleep(300);
    await shot("m09_sidebar_menu.png");
    await ESC();
    expect(await evaluate(`document.querySelector("#session-menu").hidden`), "Esc 收起菜单");
    await rightClick(3);
    await waitFor("右键菜单", `!document.querySelector("#session-menu")?.hidden`);
    await click('#session-menu [data-act="rename"]');
    await waitFor("重命名对话框", `!!document.querySelector(".dialog-input")`);
    await ESC();
    expect(await evaluate(`!document.querySelector(".dialog")`), "菜单里点「重命名…」弹同一个对话框, Esc 取消");
    expect(await evaluate(`document.querySelectorAll(${j(ROWS)})[3].querySelector(".t-copy").textContent`) === "有时间思考一下，怎么给打服", "取消后标题不变");

    // 行上的删除钮: 先弹确认, 确认后才真删
    const n0 = (await get("/api/sessions")).length;
    await click(`${LAST} .t-del`);
    await waitFor("删除确认", `!!document.querySelector('.dialog [data-x="ok"]')`);
    expect((await get("/api/sessions")).length === n0, "点删除钮先弹确认, 此时后端还没删");
    await click('.dialog [data-x="ok"]');
    await waitFor("后端已删除", `fetch("/api/sessions").then((r) => r.json()).then((l) => l.length === ${n0 - 1})`, 8000);
    await waitFor("行已消失", `document.querySelectorAll(${j(ROWS)}).length === ${n0 - 1}`, 8000);
    await away();
  }

  // ---- 提醒(T48): 到点 → 应用内横幅 + 页签未读点 + 可回看的记录; 刚建的短期待办不提前催 ----
  if (!ONLY_MOBILE) {
    console.log("\n[8.5] 提醒");
    await go(BASE + "/#work");
    await click('.tab[data-tab="today"]');   // 先停在「今日」: 提醒到达时未读点才有意义
    const dueIso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}T${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}:${String(d.getSeconds()).padStart(2, "0")}`;
    const patch = (path, body) => fetch(BASE + path, { method: "PATCH", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    // 建一条"两分钟后"的待办: 调度器 30 秒一扫, 等一整个周期, 它不该被提前催
    const fresh = await (await fetch(BASE + "/api/tasks", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ title: "两分钟后接水", due_at: dueIso(new Date(Date.now() + 2 * 60_000)) }) })).json();
    await sleep(40_000);
    const hit = (list) => list.some(r => (r.tasks || []).some(t => t.id === fresh.id));
    expect(!hit(await get("/api/reminders")), "刚建的短期待办不提前催(等了一个扫描周期, 没有提醒)");
    expect(!(await evaluate(`!!document.querySelector("#reminder-box .rem-banner")`)), "期间没有弹横幅");
    // 把到期改成"就是现在" → 下一个周期内到点
    await patch(`/api/tasks/${fresh.id}`, { due_at: dueIso(new Date(Date.now() - 1000)) });
    await waitFor("到点提醒到达", `!!document.querySelector("#reminder-box .rem-banner.show")`, 50_000);
    const latest = (await get("/api/reminders"))[0];
    expect(await evaluate(`document.querySelector(".rem-banner p").textContent`) === latest.content, "应用内横幅显示的就是这条提醒的正文");
    expect(await evaluate(`document.querySelector(".rem-banner b").textContent`) === "Echo · 待办提醒", "横幅标题点明是待办提醒");
    expect(await evaluate(`!document.querySelector("#reminder-dot").hidden`), "「提醒」页签亮起未读点");
    await sleep(400);   // 等淡入动画走完再截, 否则截到半透明的中间态
    await shot("m10_reminder_banner.png");
    await click("#reminder-box .rem-banner");   // 点横幅 → 直达「提醒」页签
    await waitFor("切到提醒页签", `document.querySelector('.tab[data-tab="reminders"]').classList.contains("active")`);
    await waitFor("提醒列表渲染", `!!document.querySelector("#reminder-list .rem-card")`);
    expect(await evaluate(`document.querySelector("#reminder-list .rem-card .rem-task .title").textContent`) === "两分钟后接水", "提醒记录里带着关联的待办");
    expect(await evaluate(`document.querySelector("#reminder-dot").hidden`), "看过之后未读点熄灭");
    await shot("m11_reminder_tab.png");
    await click("#reminder-list .rem-card [data-done]");   // 就地完成
    await waitFor("待办已完成", `fetch("/api/tasks?status=done").then((r) => r.json()).then((l) => l.some(t => t.id === ${j(fresh.id)}))`, 8000);
    await waitFor("卡片里的待办变成已完成", `(() => { const row = document.querySelector("#reminder-list .rem-card .rem-task");
      return row.classList.contains("done") && !row.querySelector("[data-done]"); })()`, 8000);
    const listed = await get("/api/reminders");
    expect(listed.length >= 1 && listed.every(r => r.trigger && r.created_at), "提醒接口按时间倒序给出记录");
    facts.reminders = { count: listed.length, latest: listed[0].trigger };
    await evaluate(`document.querySelectorAll("#reminder-box .rem-banner").forEach(b => b.remove())`);
  }

  console.log("\n[8] 深色主题 / 手机宽");
  setStorage({ "echo-theme": "dark" });
  await openModels();
  facts.darkTheme = await ui(`document.documentElement.dataset.theme`);
  await nav("glm");
  await shot("m05_dark.png");
  await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 780, deviceScaleFactor: 2, mobile: true });
  setStorage({ "echo-theme": "light" });
  await openModels();
  await shot("m06_mobile.png");
  facts.mobile = await ui(`({ cols: getComputedStyle(document.querySelector(".mp-card")).gridTemplateColumns,
    pageScrolls: document.querySelector("#settings-main").scrollHeight > document.querySelector("#settings-main").clientHeight + 1,
    overflowX: document.documentElement.scrollWidth > innerWidth,
    // 分类条在手机上是横向排布: 能横向滑动才够得着靠后的分类
    catStrip: (() => { const n = document.querySelector("#settings-nav"); return { scrollW: n.scrollWidth, clientW: n.clientWidth, scrollableX: n.scrollWidth > n.clientWidth }; })() })`);
  expect(!facts.mobile.pageScrolls && !facts.mobile.overflowX, "手机宽度: 不整页滚动、无横向溢出");
  await send("Emulation.clearDeviceMetricsOverride");

  // 密钥从头到尾没有出现在任何页面文本里
  const leaked = await evaluate(`(() => { const t = document.querySelector("#settings-main").innerText + document.querySelector("#settings-main").innerHTML;
    return ["e2e-legacy-key", "e2e-deepseek-key", "mock-key-123"].filter(k => t.includes(k)); })()`);
  expect(leaked.length === 0, "页面上没有出现任何密钥原文" + (leaked.length ? ": " + leaked.join(",") : ""));

  console.log("\n实测数据:\n" + JSON.stringify(facts, null, 2));
  console.log("\n页面问题(JS 异常 / 控制台错误):", problems.length ? "\n  " + problems.join("\n  ") : "无");
} catch (e) {
  console.error("\n✗ " + e.message);
  process.exitCode = 1;
  // 失败现场: 截图 + 页面状态, 免得每次靠猜
  try {
    writeFileSync(join(OUT, "m99_fail.png"), Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));
    console.log("失败现场 m99_fail.png |", JSON.stringify(await evaluate(`({ vw: innerWidth, vh: innerHeight, hash: location.hash,
      settingsHidden: document.querySelector("#view-settings")?.hidden,
      activeCat: document.querySelector(".scat.active")?.textContent,
      scatRects: [...document.querySelectorAll(".scat")].slice(0, 4).map(b => { const r = b.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; }),
      tabbarRect: (() => { const b = document.querySelector('#mobile-tabbar button[data-tab="settings"]'); if (!b) return null; const r = b.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; })(),
      hasNav: !!document.querySelector("#mp-nav"), navItems: document.querySelectorAll("#mp-nav .mp-item").length,
      bodyText: (document.querySelector("#settings-body")?.innerText || "").slice(0, 200),
      tabbarActive: document.querySelector("#mobile-tabbar button.active")?.dataset.tab })`)));
  } catch (e2) { console.log("(现场快照失败: " + e2.message + ")"); }
  console.log("\n实测数据(到失败为止):\n" + JSON.stringify(facts, null, 2));
  console.log("页面问题:", problems.length ? "\n  " + problems.join("\n  ") : "无");
} finally {
  try { ws?.close(); } catch { /* 已断开 */ }
  chrome.kill();
  mock.close();
  killTree(echo);       // 连同子进程一起收掉(shell → uv → python)
  await sleep(600);
  try { rmSync(profile, { recursive: true, force: true }); } catch { /* 配置目录被占用 */ }
}
