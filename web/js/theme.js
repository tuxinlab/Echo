/* 主题(深/浅): 首次跟随系统, 手动选择后记忆在 localStorage.
   index.html 头部有一段内联脚本做同样的初始化, 防止刷新闪一下错误配色. */
import { $ } from "./dom.js";

const KEY = "echo-theme";

export function currentTheme() {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

function apply(theme) {
  document.documentElement.dataset.theme = theme;
  const btn = $("#btn-theme");
  if (btn) {
    btn.textContent = theme === "light" ? "🌙" : "☀️";
    btn.title = theme === "light" ? "切换到深色主题" : "切换到浅色主题";
  }
}

export function initTheme() {
  if (!document.documentElement.dataset.theme) apply(resolve());
  apply(currentTheme());  // 刷新按钮文案
  $("#btn-theme").onclick = () => {
    const next = currentTheme() === "light" ? "dark" : "light";
    localStorage.setItem(KEY, next);
    apply(next);
  };
}

function resolve() {
  const saved = localStorage.getItem(KEY);
  if (saved === "light" || saved === "dark") return saved;
  return matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}
