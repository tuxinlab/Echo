/* 首次配置引导: 连接探测/失败分流/凭据持久化.
   桌面壳内多一步「连接模式」: 内置后端(sidecar 随应用启停) 或 自定义后端地址. */
import { $, withBusy } from "../dom.js";
import { inTauri, state } from "../store.js";

export function openSetup(err = "") {
  $("#setup-overlay").hidden = false;
  $("#setup-error").textContent = err;
  $("#setup-url").value = state.backend || "http://127.0.0.1:8317";
  /* 已存的令牌回填成密码点: 否则重连时空着点「连接」会把存储里的令牌当
     "用户想清除"删掉, 用户对着永远连不上的窗口循环(真实踩坑)。 */
  $("#setup-token").value = state.token || "";
  // 模式选择仅桌面壳有意义: 浏览器天然同源, 没有内置后端概念
  const modeWrap = $("#setup-mode");
  if (inTauri()) {
    modeWrap.hidden = false;
    const saved = localStorage.getItem("echo_backend_mode")
      || (state.backend ? "remote" : "local");
    const radio = modeWrap.querySelector(`input[value="${saved}"]`)
      || modeWrap.querySelector('input[value="local"]');
    radio.checked = true;
    syncModeFields();
  } else {
    modeWrap.hidden = true;
  }
  /* 只有"桌面壳 + 还没配上任何后端"才非填不可; 已经连着后端、只是令牌错了的情况下,
     这个整屏遮罩必须能关掉 —— 否则用户被一个没有出口的弹窗挡在能用的界面外面。
     关掉之后侧栏底部那个地址随时能把它再叫回来。 */
  $("#setup-close").hidden = inTauri() && !state.backend;
  $("#setup-close").onclick = closeSetup;
}

/* 模式=内置时藏地址/令牌栏: 地址端口和令牌都由壳自动管理, 用户零配置 */
function syncModeFields() {
  const local = document.querySelector('input[name="backend-mode"]:checked')?.value === "local";
  $("#setup-url").toggleAttribute("hidden", local);
  $("#setup-token").toggleAttribute("hidden", local);
}

function closeSetup() {
  $("#setup-overlay").hidden = true;
  // 焦点还给"看得见的那个入口": 首页进来的还回首页左下角,
  // 聚焦到隐藏视图里的元素是静默无效的, Tab 焦点会丢到文档顶部
  const lbl = $("#h-backend-label")?.checkVisibility?.() ? $("#h-backend-label") : $("#backend-label");
  lbl?.focus();
}

export async function tryConnect() {
  const mode = document.querySelector('input[name="backend-mode"]:checked')?.value
    || (inTauri() ? "local" : "remote");
  if (inTauri() && mode === "local") return connectLocal();
  return connectRemote();
}

/* 内置后端: 让 Rust 壳拉起 sidecar(幂等, 端口/令牌自动管理), 拿到就等于连上了 */
async function connectLocal() {
  const btn = $("#setup-connect");
  await withBusy(btn, async () => {
    const t = window.__TAURI_INTERNALS__;
    let info;
    try {
      info = await t.invoke("backend_spawn");   // 首次拉起需几秒(命令内部已等就绪)
    } catch (e) {
      openSetup(`内置后端启动失败: ${e}`);
      return;
    }
    localStorage.setItem("echo_backend_mode", "local");
    await finishConnect(`http://127.0.0.1:${info.port}`, info.token);
  }, "启动内置后端…");
}

async function connectRemote() {
  const url = $("#setup-url").value.trim().replace(/\/+$/, "");
  const token = $("#setup-token").value.trim();
  if (!url) { openSetup("请填写后端地址"); return; }
  const btn = $("#setup-connect");
  await withBusy(btn, async () => {
    const probe = async (opts) => {
      const r = await fetch(`${url}/api/health`, opts);
      if (r.status === 401) throw new Error("需要访问令牌");
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r;
    };
    try {
      await probe(token ? { headers: { Authorization: `Bearer ${token}` } } : {});
    } catch (e) {
      // 失败分流: no-cors 能通=被 CORS/PNA 策略拦截; 也不通=网络层不通
      let net = "OK";
      try { await fetch(`${url}/api/health`, { mode: "no-cors" }); }
      catch (e2) { net = e2.message; }
      openSetup(`连接失败 [页面源:${location.origin} 网络:${net} 原因:${e.message}]`);
      return;
    }
    localStorage.setItem("echo_backend_mode", "remote");
    await finishConnect(url, token);
  }, "连接中…");
}

/* 凭据落盘 + 首屏刷新: 两条模式路径在此汇合 */
async function finishConnect(url, token) {
  state.backend = url;
  state.token = token;
  localStorage.setItem("echo_backend", url);
  // 令牌清空时必须真的删掉: 只 setItem 会让上一次的 bearer 留在本地,
  // 下次启动带着失效令牌去敲门 → 一路 401 → 又弹回这个无法关闭的引导层。
  if (token) localStorage.setItem("echo_token", token);
  else localStorage.removeItem("echo_token");
  $("#setup-overlay").hidden = true;
  for (const el of document.querySelectorAll(".backend-label"))
    el.textContent = url === location.origin ? "本地" : url.replace(/^https?:\/\//, "");
  boot();
}

let bootFn = null;
export function setBootHandler(fn) { bootFn = fn; }
function boot() { if (bootFn) bootFn(); }
