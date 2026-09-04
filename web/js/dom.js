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

/* 按钮异步反馈: 执行期间置灰防重复点击并显示忙碌文案, 结束恢复;
   fn 抛错时右下角 toast 报错并返回 false, 成功返回 true. */
export async function withBusy(btn, fn, busyLabel = "处理中…") {
  if (!btn || btn.disabled) return false;
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = busyLabel;
  try {
    await fn();
    return true;
  } catch (e) {
    toast(`✗ ${e.message || e}`, "no");
    return false;
  } finally {
    btn.disabled = false;
    btn.textContent = orig;
  }
}

/* 轻提示: 右下角浮现, 2.6s 自动消失(kind: ok 绿 / no 红 / 空=中性) */
export function toast(msg, kind = "") {
  let box = document.getElementById("toast-box");
  if (!box) {
    box = document.createElement("div");
    box.id = "toast-box";
    document.body.appendChild(box);
  }
  const t = document.createElement("div");
  t.className = `toast ${kind}`;
  t.textContent = msg;
  box.appendChild(t);
  requestAnimationFrame(() => t.classList.add("show"));
  setTimeout(() => {
    t.classList.remove("show");
    setTimeout(() => t.remove(), 300);
  }, 2600);
}
