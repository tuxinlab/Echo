/* 主题: 三态 浅色/深色/跟随系统(存 localStorage, "system" 实时响应系统切换).
   index.html 头部有一段内联脚本做同样的初始化, 防止刷新闪一下错误配色.
   切换入口在 设置→外观 的分段开关(ui-theme), 图标按钮如存在也一并接管。 */
import { ic } from "./icons.js";
import { t } from "./i18n.js";

const KEY = "echo-theme";
const MEDIA = matchMedia("(prefers-color-scheme: light)");

export function currentTheme() {
  const saved = localStorage.getItem(KEY);
  return saved === "light" || saved === "dark" || saved === "system" ? saved : "system";
}

function systemPref() {
  return MEDIA.matches ? "light" : "dark";
}

function buttons() {
  return ["btn-theme", "h-theme"].map(id => document.getElementById(id)).filter(Boolean);
}

/* 设置面板里的主题分段开关与图标按钮共用同一份状态: 谁改了, 另一边都要跟上。
   生成时也会带一次初始 active, 所以面板在切换主题之后重新打开也不会显示成旧的。 */
function syncSeg(mode) {
  const seg = document.getElementById("ui-theme");
  if (!seg) return;
  seg.querySelectorAll("button").forEach(b =>
    b.classList.toggle("active", b.dataset.themeVal === mode));
}

export function setTheme(mode) {
  localStorage.setItem(KEY, mode === "light" || mode === "dark" ? mode : "system");
  apply();
}

function apply() {
  const mode = currentTheme();
  const eff = mode === "system" ? systemPref() : mode;
  document.documentElement.dataset.theme = eff;
  const next = eff === "light" ? "dark" : "light";
  const title = eff === "light" ? t("theme.toDark") : t("theme.toLight");
  const html = ic(eff === "light" ? "moon" : "sun");
  for (const btn of buttons()) { btn.innerHTML = html; btn.title = title; btn.dataset.next = next; }
  syncSeg(mode);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = eff === "light" ? "#f6f5f2" : "#141413";
  // 桌面壳: 标题栏跟手染色(首屏那次在 theme-boot.js), 跟随系统切换时也要跟上
  window.__TAURI_INTERNALS__?.invoke("set_caption_color", { theme: eff })?.catch?.(() => {});
}

function toggle() {
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  localStorage.setItem(KEY, next);
  apply();
}

export function initTheme() {
  apply();   // 刷新 data-theme/按钮图标/meta 色(boot 脚本已先解析过一次)
  buttons().forEach(b => { b.onclick = toggle; });
  // 跟随系统模式下, 系统切换深浅时实时跟进
  MEDIA.addEventListener("change", () => { if (currentTheme() === "system") apply(); });
}
