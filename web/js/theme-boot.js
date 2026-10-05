/* 首屏引导(原 inline 于 index.html, 为满足 CSP script-src 'self' 外置):
   在样式表加载前定好 data-theme 与 --fs, 避免刷新时闪一下错误配色/字号。
   状态栏色(theme-color)由 theme.js 在初始化时按主题改写, 这里只留深色兜底值。
   --fs 只认 13/14/15/16 四档, 与 js/typography.js 的 FONT_SIZES 保持一致。
   必须在 head 里同步加载(不带 defer), 晚于样式表就失去意义。 */
(function () {
  var t = localStorage.getItem("echo-theme");
  if (t !== "light" && t !== "dark")
    t = matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  document.documentElement.dataset.theme = t;
  var fs = parseInt(localStorage.getItem("echo-fs"), 10);
  if (fs >= 13 && fs <= 16)
    document.documentElement.style.setProperty("--fs", fs + "px");
})();
