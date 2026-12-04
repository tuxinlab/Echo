/* 首屏引导(原 inline 于 index.html, 为满足 CSP script-src 'self' 外置):
   在样式表加载前定好 data-theme 与 --fs, 避免刷新时闪一下错误配色/字号。
   状态栏色(theme-color)由 theme.js 在初始化时按主题改写, 这里只留深色兜底值。
   --fs 只认 13/14/15/16 四档, 与 js/typography.js 的 FONT_SIZES 保持一致。
   T53: 顺带把界面语言写到 <html lang>(CJK 字体选择/读屏用), 语言表由 i18n.js 在启动时加载。
   必须在 head 里同步加载(不带 defer), 晚于样式表就失去意义。 */
(function () {
  var t = localStorage.getItem("echo-theme");
  if (t !== "light" && t !== "dark")
    t = matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  document.documentElement.dataset.theme = t;
  var fs = parseInt(localStorage.getItem("echo-fs"), 10);
  if (fs >= 13 && fs <= 16)
    document.documentElement.style.setProperty("--fs", fs + "px");
  // 界面语言: 只认 zh-CN / en-US, 与 js/i18n.js 的 SUPPORTED_LANGS 保持一致
  var lang = localStorage.getItem("echo-lang");
  document.documentElement.lang = (lang === "en-US" || lang === "zh-CN")
    ? lang
    : ((navigator.language || "").toLowerCase().indexOf("en") === 0 ? "en-US" : "zh-CN");
  // 桌面壳: 顺手把原生标题栏染成画布色(Win11 DWM, 见 desktop/src-tauri 的 set_caption_color),
  // 否则顶部那条系统色带压在画布上, 怎么改 CSS 都还是"独立的一层"。浏览器里没有此内核, 直接跳过。
  if (window.__TAURI_INTERNALS__)
    window.__TAURI_INTERNALS__.invoke("set_caption_color", { theme: t }).catch(function () {});
})();
