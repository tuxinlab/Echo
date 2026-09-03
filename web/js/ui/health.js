/* 服务状态点. */
import { api } from "../api.js";
import { $ } from "../dom.js";

export async function pingHealth() {
  try { await api("/health"); $("#conn-dot").className = "dot on"; }
  catch { $("#conn-dot").className = "dot off"; }
}
