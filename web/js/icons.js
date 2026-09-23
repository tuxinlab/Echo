/* 界面图标: 复用 index.html 里的 <symbol> 符号表。
   模板里一律 ic('check') 而不是塞 emoji —— emoji 只留给"内容"(如情绪标记)。 */
export const ic = (name, cls = "") =>
  `<svg class="ic${cls ? " " + cls : ""}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
