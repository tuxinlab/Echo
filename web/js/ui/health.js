/* 服务状态点: 工作台左下角与首页右上角各一个, 同步更新。 */
import { api } from "../api.js";

export async function pingHealth() {
  let ok = true;
  try { await api("/health"); } catch { ok = false; }
  for (const id of ["conn-dot", "h-conn-dot"]) {
    const el = document.getElementById(id);
    if (el) el.className = `dot ${ok ? "on" : "off"}`;
  }
}
