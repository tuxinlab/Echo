/* 首次配置引导: 连接探测/失败分流/凭据持久化. */
import { $, withBusy } from "../dom.js";
import { state } from "../store.js";

export function openSetup(err = "") {
  $("#setup-overlay").hidden = false;
  $("#setup-error").textContent = err;
  $("#setup-url").value = state.backend || "http://127.0.0.1:8317";
}

export async function tryConnect() {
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
    state.backend = url;
    state.token = token;
    localStorage.setItem("echo_backend", url);
    if (token) localStorage.setItem("echo_token", token);
    $("#setup-overlay").hidden = true;
    $("#backend-label").textContent = url === location.origin ? "本地" : url.replace(/^https?:\/\//, "");
    boot();
  }, "连接中…");
}

let bootFn = null;
export function setBootHandler(fn) { bootFn = fn; }
function boot() { if (bootFn) bootFn(); }
