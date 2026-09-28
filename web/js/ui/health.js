/* 连接状态点: 工作台左下角与首页右上角各一个, 同步更新。
   原先是并排两个一模一样的绿点(一个探 HTTP、一个探 WS)—— 同色同形看不出区别,
   等于没有信息。合并成一个三态点: 绿=都通, 黄=后端在但推送断了(收不到主动提醒),
   红=后端不通。灰=还没探到: 冷启动那一瞬先灰着, 别把"未知"画成"正常"。 */
import { api } from "../api.js";

const st = { http: null, ws: null };

const TEXT = {
  off: "连不上后端",
  warn: "后端正常，但主动提醒没连上",
  idle: "正在确认连接",
  on: "后端与主动提醒都正常",
};

function paint() {
  const level = st.http === false ? "off"
    : st.http === null || st.ws === null ? "idle"
    : st.ws === false ? "warn" : "on";
  for (const el of document.querySelectorAll(".conn-dot")) {
    el.className = `dot conn-dot ${level}`;
    el.title = TEXT[level];
    el.setAttribute("aria-label", `连接状态：${TEXT[level]}`);
  }
}

export function setWsStatus(ok) { st.ws = ok; paint(); }

export async function pingHealth() {
  let ok = true;
  try { await api("/health"); } catch { ok = false; }
  st.http = ok;
  paint();
}
