/* 连接状态点: 工作台与首页的左下角各一个, 同步更新。
   原先是并排两个一模一样的绿点(一个探 HTTP、一个探 WS)—— 同色同形看不出区别,
   等于没有信息。合并成一个三态点: 绿=都通, 黄=后端在但推送断了(收不到主动提醒),
   红=后端不通。灰=还没探到: 冷启动那一瞬先灰着, 别把"未知"画成"正常"。 */
import { api } from "../api.js";
import { t } from "../i18n.js";

const st = { http: null, ws: null };

/* T53: 状态文案值为语言表 key(不再硬编码中文), 调用处用 t(TEXT[level]) 取当前语言 */
const TEXT = {
  off: "health.off",
  warn: "health.warn",
  idle: "health.idle",
  on: "health.on",
};

function paint() {
  const level = st.http === false ? "off"
    : st.http === null || st.ws === null ? "idle"
    : st.ws === false ? "warn" : "on";
  for (const el of document.querySelectorAll(".conn-dot")) {
    el.className = `dot conn-dot ${level}`;
    el.title = t(TEXT[level]);
    el.setAttribute("aria-label", t("health.statusAria", { s: t(TEXT[level]) }));
  }
}

export function setWsStatus(ok) { st.ws = ok; paint(); }

export async function pingHealth() {
  let ok = true;
  try { await api("/health"); } catch { ok = false; }
  const wasDown = st.http === false;   // 上一次明确探到过不通(不是"还没探过")
  st.http = ok;
  paint();
  /* 后端从"不通"恢复: 只把点涂绿不够。启动时后端还没起来的话, 会话栏/面板停在
     「连不上后端」, 而它们没有任何定时重试 —— 点绿了列表还是死的(实测 45 秒后依旧)。
     恢复的这一刻广播出去, 由 live.js 把看得见的视图对一遍账。
     用事件而不是直接 import live.js: live.js → sessions.js → chat.js → 本模块, 会成环。 */
  if (ok && wasDown) window.dispatchEvent(
    new CustomEvent("echo:backend-recovered"));
}
