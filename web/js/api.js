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

/* 后端报错体是 {"detail": "…"}(HTTPException)或 pydantic 的 detail 数组(校验失败).
   以前整个塞进 Error.message, 用户看到的是 `422 {"detail":"…"}` 这种原始 JSON.
   这里抽出人话; 抽不出就退回截断的原文. */
async function errorText(r) {
  const raw = await r.text();
  try {
    const d = JSON.parse(raw).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d)) {
      // pydantic: [{loc:["body","field"], msg:"..."}]
      const parts = d.map(x => {
        const loc = (x.loc || []).filter(k => k !== "body").join(".");
        return loc ? `${loc}: ${x.msg}` : x.msg;
      }).filter(Boolean);
      if (parts.length) return parts.join("; ");
    }
  } catch { /* 不是 JSON 报错体: 原样透出 */ }
  return raw.slice(0, 200);
}

async function api(path, opts = {}) {
  const r = await fetch(apiUrl(path), {
    ...opts,
    headers: { ...headers(!(opts.body instanceof FormData)), ...(opts.headers || {}) },
  });
  if (r.status === 401) {
    if (onUnauthorized) onUnauthorized(t("api.tokenInvalid"));
    throw new Error("401");
  }
  if (!r.ok) throw new Error(`${r.status} ${await errorText(r)}`);
  return r;
}

export { api, apiUrl, headers };
