/* HTTP 客户端: 统一地址/鉴权头/错误分流.
   401 时不直接依赖 UI 模块 —— 由 setup 模块注册处理器, 解除循环依赖. */
import { state } from "./store.js";
import { t } from "./i18n.js";

const apiUrl = (path) => `${state.backend || ""}/api${path}`;

function headers(json = true) {
  const h = {};
  if (json) h["Content-Type"] = "application/json";
  if (state.token) h["Authorization"] = `Bearer ${state.token}`;
  return h;
}

let onUnauthorized = null;
export function setUnauthorizedHandler(fn) { onUnauthorized = fn; }

async function api(path, opts = {}) {
  const r = await fetch(apiUrl(path), {
    ...opts,
    headers: { ...headers(!(opts.body instanceof FormData)), ...(opts.headers || {}) },
  });
  if (r.status === 401) {
    if (onUnauthorized) onUnauthorized(t("api.tokenInvalid"));
    throw new Error("401");
  }
  if (!r.ok) throw new Error(`${r.status} ${(await r.text()).slice(0, 200)}`);
  return r;
}

export { api, apiUrl, headers };
