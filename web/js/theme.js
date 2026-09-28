/* 主题(深/浅): 首次跟随系统, 手动选择后记忆在 localStorage.
   index.html 头部有一段内联脚本做同样的初始化, 防止刷新闪一下错误配色.
   工作台与首页各有一个切换按钮, 这里统一接管。 */
import { ic } from "./icons.js";

const KEY = "echo-theme";

export function currentTheme() {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

function buttons() {
  return ["btn-theme", "h-theme"].map(id => document.getElementById(id)).filter(Boolean);
}

/* 设置面板里的"浅色/深色"分段开关和图标按钮共用同一份状态: 谁改了, 另一边都要跟上。
   生成时也会带一次初始 active, 所以面板在切换主题之后重新打开也不会显示成旧的。 */
function syncSeg(theme) {
  const seg = document.getElementById("ui-theme");
  if (!seg) return;
  seg.querySelectorAll("button").forEach(b =>
    b.classList.toggle("active", b.dataset.themeVal === theme));
}

export function setTheme(name) {
  const theme = name === "light" ? "light" : "dark";
  localStorage.setItem(KEY, theme);
  apply(theme);
}

function apply(theme) {
  document.documentElement.dataset.theme = theme;
  const next = theme === "light" ? "dark" : "light";
  const title = theme === "light" ? "切换到深色主题" : "切换到浅色主题";
  const html = ic(theme === "light" ? "moon" : "sun");
  for (const btn of buttons()) { btn.innerHTML = html; btn.title = title; btn.dataset.next = next; }
  syncSeg(theme);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = theme === "light" ? "#f6f5f2" : "#141413";
}

function toggle() {
  const next = currentTheme() === "light" ? "dark" : "light";
  localStorage.setItem(KEY, next);
  apply(next);
}

export function initTheme() {
  if (!document.documentElement.dataset.theme) apply(resolve());
  else apply(currentTheme());   // 刷新按钮图标与 meta 色
  buttons().forEach(b => { b.onclick = toggle; });
}

function resolve() {
  const saved = localStorage.getItem(KEY);
  if (saved === "light" || saved === "dark") return saved;
  return matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}
