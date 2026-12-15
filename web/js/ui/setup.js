/* 首次配置引导: 连接探测/失败分流/凭据持久化.
   桌面壳内多一步「连接模式」: 内置后端(sidecar 随应用启停) 或 自定义后端地址. */
import { $, confirmBox, esc, withBusy } from "../dom.js";
import { t } from "../i18n.js";
import { inTauri, state } from "../store.js";

/* T67: 用户点过「先不用，回头再配」后, 后台 401(启动拉数据/切页/30s 探活)不许再把
   向导弹回来 —— 否则一点别的页面(或等 30 秒)就弹回, 等于关不掉。401 传播的自动打开
   带 auto 标记并在抑制期短路; 显式打开(点后端地址/发送吃 401/连接失败)解除抑制照常弹。 */
let autoSuppressed = false;

export function openSetup(err = "", { auto = false } = {}) {
  if (auto && autoSuppressed) return;
  if (!auto) autoSuppressed = false;
  $("#setup-overlay").hidden = false;
  $("#setup-error").textContent = err;
  /* 后台请求吃 401 会反复重开向导(setUnauthorizedHandler), 字段每次都被重置成
     state||默认 —— 首次配置的用户输入就这样被打掉。输入草稿即时落 localStorage,
     这里优先恢复; 连接成功由 finishConnect 清除。 */
  $("#setup-url").value = state.backend || localStorage.getItem("echo_setup_url_draft")
    || "http://127.0.0.1:8317";
  /* 已存的令牌回填成密码点: 否则重连时空着点「连接」会把存储里的令牌当
     "用户想清除"删掉, 用户对着永远连不上的窗口循环(真实踩坑)。 */
  $("#setup-token").value = state.token || localStorage.getItem("echo_setup_token_draft") || "";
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
    discoverInstances();   // T54: 后台探测本机已有实例, 找到就在向导顶部给一键入口
  } else {
    modeWrap.hidden = true;
  }
  /* 只有"桌面壳 + 还没配上任何后端"才非填不可; 已经连着后端、只是令牌错了的情况下,
     这个整屏遮罩必须能关掉 —— 否则用户被一个没有出口的弹窗挡在能用的界面外面。
     关掉之后侧栏底部那个地址随时能把它再叫回来。 */
  $("#setup-close").hidden = inTauri() && !state.backend;
  $("#setup-close").onclick = closeSetup;
}

/* T54 本机实例发现: 用户机器上往往已经跑着一份带全部数据的 `python main.py`,
   让他自己去翻 config.yaml 抄令牌才能连上太折磨。这里扫 8317-8326, 找到就渲染成
   "点一下就连"的卡片。探测失败/没找到都安静隐藏 —— 绝不挡住手填路径。 */
let discovering = false;
async function discoverInstances() {
  if (discovering) return;
  discovering = true;
  const box = $("#setup-found");
  if (!box) return;
  try {
    const tauri = window.__TAURI_INTERNALS__;
    const list = await tauri.invoke("discover_local_instances");
    if (!Array.isArray(list) || !list.length) { box.hidden = true; return; }
    // 有令牌的排前面(能直接连), 数据目录非空的更靠前(那才是用户真正的数据)
    list.sort((a, b) => {
      const score = (x) => (x.token ? 2 : 0) + (x.data_dir ? 1 : 0);
      return score(b) - score(a);
    });
    box.innerHTML = `
      <div class="found-head">${t("setup.foundTitle")}</div>
      ${list.map((it, i) => `
        <button class="found-item" data-idx="${i}">
          <span class="found-port">127.0.0.1:${it.port}</span>
          <span class="found-meta">${
            it.token ? t("setup.foundReady")
            : it.auth_required ? t("setup.foundNeedToken")
            : t("setup.foundOpen")
          }${it.data_dir ? ` · ${esc(it.data_dir)}` : ""}</span>
          <span class="found-go">${t("setup.foundConnect")}</span>
        </button>`).join("")}
      <div class="found-hint">${t("setup.foundHint")}</div>`;
    box.hidden = false;
    box.querySelectorAll(".found-item").forEach(b => {
      b.onclick = () => {
        const it = list[Number(b.dataset.idx)];
        // 走自定义后端路径: 地址/令牌填好后再走一次真实探测, 失败会给出明确原因
        document.querySelector('input[name="backend-mode"][value="remote"]').checked = true;
        syncModeFields();
        $("#setup-url").value = `http://127.0.0.1:${it.port}`;
        $("#setup-token").value = it.token || "";
        // 需要令牌而壳不知道它(用户自己 python main.py 跑的实例): 直接连必然 401 ——
        // 把焦点放进令牌框并说清去哪儿找, 而不是发一次注定失败的请求
        if (!it.token && it.auth_required) {
          $("#setup-token").focus();
          $("#setup-error").textContent = t("setup.foundNeedTokenHint");
          return;
        }
        tryConnect();
      };
    });
  } catch {
    box.hidden = true;
  } finally {
    discovering = false;
  }
}

/* 模式=内置时藏地址/令牌栏: 地址端口和令牌都由壳自动管理, 用户零配置 */
function syncModeFields() {
  const local = document.querySelector('input[name="backend-mode"]:checked')?.value === "local";
  $("#setup-url").toggleAttribute("hidden", local);
  $("#setup-token").toggleAttribute("hidden", local);
}

function closeSetup() {
  autoSuppressed = true;   // 用户明确说「先不用」: 后续后台 401 不再自动弹向导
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
  const tauri = window.__TAURI_INTERNALS__;   // 改名避开 i18n 的 t(T53): 原名会把 t() 顶掉
  await withBusy(btn, async () => {
    /* T54: 内置后端是独立空库。用户机器上若已经跑着一份带数据的实例(常见于先在源码里
       跑过 python main.py 的人), 直接起内置后端会让他以为"数据全没了"。
       启动前先问一句, 默认建议连现有实例。 */
    try {
      const found = await tauri.invoke("discover_local_instances");
      const withData = (found || []).filter(x => x.data_dir);
      if (withData.length) {
        const first = withData[0];
        const useExisting = await confirmBox({
          title: t("setup.foundConflictTitle"),
          body: t("setup.foundConflictBody", { port: first.port, dir: first.data_dir }),
          ok: t("setup.foundConnect"),
          cancel: t("setup.startEmpty"),
        });
        if (useExisting) {
          document.querySelector('input[name="backend-mode"][value="remote"]').checked = true;
          syncModeFields();
          $("#setup-url").value = `http://127.0.0.1:${first.port}`;
          $("#setup-token").value = first.token || "";
          await finishConnect(`http://127.0.0.1:${first.port}`, first.token || "");
          return;
        }
      }
    } catch { /* 探测失败不挡路: 直接按用户点的内置后端走 */ }
    let info;
    try {
      info = await tauri.invoke("backend_spawn");   // 首次拉起需几秒(命令内部已等就绪)
    } catch (e) {
      openSetup(`${t("setup.builtinFailed")}: ${e}`);
      return;
    }
    localStorage.setItem("echo_backend_mode", "local");
    await finishConnect(`http://127.0.0.1:${info.port}`, info.token);
  }, t("setup.starting"));
}

async function connectRemote() {
  const url = $("#setup-url").value.trim().replace(/\/+$/, "");
  const token = $("#setup-token").value.trim();
  if (!url) { openSetup(t("setup.needUrl")); return; }
  const btn = $("#setup-connect");
  await withBusy(btn, async () => {
    const probe = async (opts) => {
      const r = await fetch(`${url}/api/health`, opts);
      if (r.status === 401) throw new Error(t("setup.needToken"));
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
      openSetup(t("setup.connectFailed", { origin: location.origin, net, msg: e.message }));
      return;
    }
    localStorage.setItem("echo_backend_mode", "remote");
    await finishConnect(url, token);
  }, t("setup.connecting"));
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
  /* 清草稿: 连接已成功, 旧草稿再留着只会让下次重开向导时冒出过期值 */
  localStorage.removeItem("echo_setup_url_draft");
  localStorage.removeItem("echo_setup_token_draft");
  $("#setup-overlay").hidden = true;
  autoSuppressed = false;   // 连接成功: 清掉「先不用」抑制, 下次异常照常提示
  for (const el of document.querySelectorAll(".backend-label"))
    el.textContent = url === location.origin ? t("nav.local") : url.replace(/^https?:\/\//, "");
  boot();
}

let bootFn = null;
export function setBootHandler(fn) { bootFn = fn; }
function boot() { if (bootFn) bootFn(); }
