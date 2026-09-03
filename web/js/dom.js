/* DOM 小工具与展示常量. */
export const $ = (s) => document.querySelector(s);

export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

export const EMOTION_EMOJI = { happy: "😊", calm: "😌", excited: "🤩", concerned: "🤔", playful: "😜", proud: "🌟", neutral: "🙂" };
export const TOOL_LABEL = { create_task: "新建待办", list_tasks: "查看待办", update_task: "更新待办" };

export function fmtDue(iso) {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const over = d < now;
  const sameYear = d.getFullYear() === now.getFullYear();
  const s = `${sameYear ? "" : d.getFullYear() + "/"}${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  return over ? `⚠ ${s}` : s;
}

export function autoGrow(ta) {
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight, 160) + "px";
}
