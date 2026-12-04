/* i18n(T53): 界面语言 zh-CN / en-US. 参考 ZCode 的轻量自研方案(零依赖零构建):
   扁平点号 key + {name} 占位符替换 + 缺 key 回退(英文缺 → 中文, 再缺 → 显示 key 本身, 不崩).
   与 theme.js 同构: localStorage 持久化 + 根元素属性 + 立即生效.
   不翻译边界(与 ZCode 一致): 日志/协议枚举/工具名(内部标识)/给模型的提示词/后端返回的错误正文. */

const KEY = "echo-lang";           // localStorage: "zh-CN" | "en-US"
export const SUPPORTED_LANGS = ["zh-CN", "en-US"];
export const LANG_NATIVE_NAMES = { "zh-CN": "中文", "en-US": "English" };
export const DEFAULT_LANG = "zh-CN";

/* 语言表由 i18n-locales.js 注册进来(模块自持表 + 根表 spread) */
let MESSAGES = {};
let current = DEFAULT_LANG;
const listeners = new Set();

export function getLang() { return current; }

/** 解析任意输入为受支持语言(非法/空 → 默认中文) */
export function resolveLang(v) {
  if (typeof v !== "string") return DEFAULT_LANG;
  const s = v.trim().toLowerCase();
  if (s.startsWith("zh")) return "zh-CN";
  if (s.startsWith("en")) return "en-US";
  return SUPPORTED_LANGS.includes(v) ? v : DEFAULT_LANG;
}

/** 翻译: t("settings.locale", {name: "x"}) → 当前语言文案; 缺 key 回退中文→key */
export function t(id, values) {
  const table = MESSAGES[current] || {};
  let msg = table[id];
  if (msg == null) msg = (MESSAGES["zh-CN"] || {})[id];
  if (msg == null) return id;
  if (values) {
    for (const [k, v] of Object.entries(values)) msg = msg.replaceAll(`{${k}}`, String(v));
  }
  return msg;
}

/** 单复数: 中文无复数, 英文按 n 选 one/other 后缀 key(调用侧选 key, 无 ICU) */
export function tn(id, n, values) {
  const suffix = (current === "en-US" && n === 1) ? "one" : "other";
  return t(`${id}.${suffix}`, { n, ...values });
}

export function initI18n() {
  let saved = null;
  try { saved = localStorage.getItem(KEY); } catch {}
  current = resolveLang(saved || navigator.language || DEFAULT_LANG);
  applyLang();
  return current;
}

/** 切换语言: 持久化 → 根元素 lang 属性 → 通知订阅者(各视图重渲染) */
export function setLang(lang) {
  const next = resolveLang(lang);
  if (next === current) return;
  current = next;
  try { localStorage.setItem(KEY, next); } catch {}
  applyLang();
  for (const fn of listeners) { try { fn(next); } catch {} }
}

/** 静态文案统一改写: data-i18n 系列标记 → 当前语言 */
export function applyLang() {
  document.documentElement.lang = current;
  for (const el of document.querySelectorAll("[data-i18n]")) {
    const val = t(el.dataset.i18n);
    const attr = el.dataset.i18nAttr;
    if (attr) el.setAttribute(attr, val); else el.textContent = val;
  }
  for (const el of document.querySelectorAll("[data-i18n-placeholder]"))
    el.setAttribute("placeholder", t(el.dataset.i18nPlaceholder));
  for (const el of document.querySelectorAll("[data-i18n-title]"))
    el.setAttribute("title", t(el.dataset.i18nTitle));
  for (const el of document.querySelectorAll("[data-i18n-aria]"))
    el.setAttribute("aria-label", t(el.dataset.i18nAria));
  const docTitle = document.documentElement.dataset.i18nDocTitle;
  if (docTitle) document.title = t(docTitle);
}

/** 订阅语言变化(返回取消函数). 各视图用它触发重渲染. */
export function onLangChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** 语言表注册入口(由 i18n-locales.js 调用; 测试也可注入) */
export function registerMessages(all) { MESSAGES = all; }
