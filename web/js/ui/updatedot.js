/* 发现新版本红点: 壳在启动 8 秒后自动检查 / 手动检查后经 update-status 事件推状态.
   状态为 available(有新版本)或 ready(已下载待安装)时, 设置齿轮(首页/工作台)亮红点,
   引导去设置「运行状态」的更新卡片; 点开设置即视为已读(按版本号记, 下次新版本会再亮).
   与送达故障红点(#settings-dot)分开元素, 互不踩隐显. */
const DOTS = ["#update-dot", "#h-update-dot"];
let last = null;
let seenVersion = null;

function shouldShow() {
  return !!(last && (last.phase === "available" || last.phase === "ready")
    && last.version && last.version !== seenVersion);
}

function paint() {
  const show = shouldShow();
  DOTS.forEach((id) => {
    const d = document.getElementById(id);
    if (d) d.hidden = !show;
  });
}

/** 设置页已打开(或用户点了齿轮): 当前待更新的版本标记为已读, 红点熄灭 */
export function markUpdateSeen() {
  if (last && last.version) seenVersion = last.version;
  paint();
}

/** 是否有待查看的更新红点(main.js 据此决定点齿轮后是否直接落到「运行状态」) */
export function pendingUpdate() {
  return shouldShow();
}

function onStatus(st) {
  last = st || last;
  // 设置页正开着: 用户已经在能看见更新卡片的地方, 不必再亮红点, 直接记已读
  const sv = document.getElementById("view-settings");
  if (sv && !sv.hidden && last && last.version) seenVersion = last.version;
  paint();
}

export function initUpdateDot() {
  if (!window.__TAURI__) return;
  window.__TAURI__.event.listen("update-status", (e) => onStatus(e.payload));
  // 页面加载时状态可能已经是 available(启动检查在设置页打开前就完成了)
  window.__TAURI_INTERNALS__?.invoke("update_status").then((st) => {
    if (!last) onStatus(st);
  }).catch(() => {});
}
