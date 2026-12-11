/* 送达账本红点(T61): 渠道投递失败且未被查看 → 设置齿轮亮红点, 引导去通知区处理.
   刷新时机: boot 一次(main.js) + WS change(push_status)(live.js) + 断线重连对账(reconcile).
   查看即已读: 设置页通知区挂载时调 ackPushDot() —— 与提醒页未读点同一交互心智. */
import { api } from "../api.js";
import { $ } from "../dom.js";

export async function refreshPushDot() {
  const dot = $("#settings-dot");
  if (!dot) return;
  try {
    const r = await api("/push/status").then((x) => x.json());
    dot.hidden = !r.unread;
  } catch {
    dot.hidden = true;   // 后端不在: 不亮点误导
  }
}

export function ackPushDot() {
  api("/push/status/ack", { method: "POST" })
    .then(() => { const d = $("#settings-dot"); if (d) d.hidden = true; })
    .catch(() => {});
}
