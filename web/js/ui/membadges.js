/* 对话内记忆徽章(T38): 助手回复里的 [m:xxxxxxxx] 引用标记 → 可确认/存疑的记忆卡片.
   标记由后端注入上下文时带出(每条记忆 8 位短 id), 模型按约定在句尾标注;
   点击 ✓/? 直接调 confirm/unsure 路由 —— 审计从事后翻面板变成对话内顺手反馈,
   trust 乘数(confirmed 1.1 / unsure 0.55)的数据源也由此丰富起来。
   渲染走文本节点替换而不是在 HTML 字符串上做正则: 不会误伤属性与代码块结构,
   内容本身就是转义后的安全文本, data-mid 再卡死为 8 位十六进制。 */
import { api } from "../api.js";
import { esc, toast } from "../dom.js";
import { t } from "../i18n.js";
import { ic } from "../icons.js";

const MEM_REF_RX = /\[m:([0-9a-f]{8})\]/g;

/* 扫 rootEl 下所有文本节点, 把引用标记替换成徽章。幂等: 已替换的标记不在文本节点里。 */
export function decorateMemBadges(rootEl) {
  if (!rootEl || !rootEl.querySelectorAll) return;
  const walker = document.createTreeWalker(rootEl, NodeFilter.SHOW_TEXT);
  const targets = [];
  while (walker.nextNode()) {
    MEM_REF_RX.lastIndex = 0;
    if (MEM_REF_RX.test(walker.currentNode.nodeValue)) targets.push(walker.currentNode);
  }
  for (const node of targets) {
    const text = node.nodeValue;
    const frag = document.createDocumentFragment();
    let last = 0;
    MEM_REF_RX.lastIndex = 0;
    let mch;
    while ((mch = MEM_REF_RX.exec(text))) {
      if (mch.index > last) frag.appendChild(document.createTextNode(text.slice(last, mch.index)));
      frag.appendChild(badge(mch[1]));
      last = mch.index + mch[0].length;
    }
    if (last < text.length) frag.appendChild(document.createTextNode(text.slice(last)));
    node.parentNode.replaceChild(frag, node);
  }
}

function badge(mid) {
  const el = document.createElement("span");
  el.className = "mem-badge";
  el.dataset.mid = mid;
  el.innerHTML = `${ic("archive", "sm")}<span class="mb-t">${esc(t("memories.title"))}</span>`
    + `<button type="button" class="mb-ok" title="${esc(t("memories.true"))}">✓</button>`
    + `<button type="button" class="mb-q" title="${esc(t("memories.unsure"))}">?</button>`;
  el.querySelector(".mb-ok").onclick = () => judge(el, mid, "confirm");
  el.querySelector(".mb-q").onclick = () => judge(el, mid, "unsure");
  return el;
}

async function judge(el, mid, action) {
  try {
    const r = await api(`/memories/${mid}/${action}`, { method: "POST" });
    const j = await r.json();
    if (!j.ok) throw new Error(j.error || t("membadges.actionFailed"));
    el.classList.add(action === "confirm" ? "ok" : "q");
    el.querySelector(".mb-t").textContent = t(action === "confirm" ? "memories.confirmed" : "memories.markedUnsure");
    el.querySelectorAll("button").forEach(b => b.remove());
  } catch (e) {
    toast(`✗ ${t("memories.feedbackFailed")}: ${e.message}`, "no");
  }
}
