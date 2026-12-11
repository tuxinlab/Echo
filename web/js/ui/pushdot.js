/* 送达账本红点(T61): 渠道投递失败且未被查看 → 设置齿轮亮红点, 引导去通知区处理.
   两级引导: 齿轮(#settings-dot) → 设置分类「通知与推送」(#notify-dot) → 打开该分类即已读.
   刷新时机: boot 一次(main.js) + WS change(push_status)(live.js) + 断线重连对账(reconcile);
   设置页每次(重)渲染导航列后也会刷一次(分类红点元素是随导航生成的).
   查看即已读: 设置页通知区挂载时调 ackPushDot() —— 与提醒页未读点同一交互心智. */
import { api } from "../api.js";
import { $ } from "../dom.js";

const DOTS = ["#settings-dot", "#notify-dot"];

export async function refreshPushDot() {
  const dots = DOTS.map((id) => $(id)).filter(Boolean);
  if (!dots.length) return;
  try {
    const r = await api("/push/status").then((x) => x.json());
    dots.forEach((d) => { d.hidden = !r.unread; });
  } catch {
    dots.forEach((d) => { d.hidden = true; });   // 后端不在: 不亮点误导
  }
}

export function ackPushDot() {
  api("/push/status/ack", { method: "POST" })
    .then(() => { DOTS.forEach((id) => { const d = $(id); if (d) d.hidden = true; }); })
    .catch(() => {});
}
