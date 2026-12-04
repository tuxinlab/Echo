/* 界面字号: style.css 里所有文字尺寸都由 --fs 单基准派生(calc(var(--fs) - 3px) 这种),
   所以这里只改一个自定义属性就能整体缩放, 图标/间距/圆角不跟着变——这正是当初把
   字号收敛成单基准的目的。index.html 头部有同源的引导脚本, 刷新时不会先闪一下默认字号。 */

const KEY = "echo-fs";
/* 第二列是语言表 key(T53): 渲染时 t(key) 取当前语言标签, 不能存死中文 */
export const FONT_SIZES = [
  [13, "ui.fs.small"],
  [14, "ui.fs.normal"],
  [15, "ui.fs.large"],
  [16, "ui.fs.xlarge"],
];

function sanitize(v) {
  const n = parseInt(v, 10);
  return FONT_SIZES.some(([px]) => px === n) ? n : null;
}

export function currentFs() {
  return sanitize(localStorage.getItem(KEY)) ?? 14;
}

export function setFontScale(px) {
  const n = sanitize(px);
  if (n === null) return;
  localStorage.setItem(KEY, String(n));
  document.documentElement.style.setProperty("--fs", `${n}px`);
}

/* 引导脚本已经设过就不重复写; 缺省时(比如脚本被禁用)兜一次。 */
export function initTypography() {
  const inline = getComputedStyle(document.documentElement).getPropertyValue("--fs").trim();
  if (inline !== `${currentFs()}px`) setFontScale(currentFs());
}
