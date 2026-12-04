/* i18n 根表聚合(T53): 模块自持表 + 根表 spread(ZCode 的 localeMessages.ts 同构).
   新语言: 建 locales/<lang>.js, 在这里登记; 缺 key 由 i18n.js 的 t() 回退中文. */
import { registerMessages } from "./i18n.js";
import zhCN from "./locales/zh-CN.js";
import enUS from "./locales/en-US.js";

export const MESSAGES = {
  "zh-CN": zhCN,
  "en-US": enUS,
};

registerMessages(MESSAGES);
