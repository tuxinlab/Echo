/* 模型供应商目录 —— 设置页「模型」左导航的数据源(预设: 地址与常见模型都填好, 用户只需填 API Key).
   地址与模型清单取自 ZCode 的内置目录(config/provider/zcode-builtin.json, 2026-11 版)。两点要紧:
   - ZCode 里不少家走的是 Anthropic 协议端点, 而 Echo 的网关只讲 OpenAI 兼容协议;
     这里的 base 是各家的 OpenAI 兼容地址(2026-11 逐个用无密钥空请求探测过: 全部有响应、无 404)。
   - 清单只是"常见默认值", 服务商上新后就会过时 —— 设置页的「从服务商获取」拉的是实时清单。
     Google Gemini 与本地两家不在 ZCode 目录里, 用的是各自的公开地址。 */
export const PROVIDER_CATALOG = [
  { id: "glm", name: "智谱 GLM", region: "cn", base: "https://open.bigmodel.cn/api/paas/v4",
    keyUrl: "https://bigmodel.cn/usercenter/proj-mgmt/apikeys",
    logo: "icons/providers/bigmodel.svg",
    models: ["GLM-5.3", "GLM-5.3-Flash", "GLM-5V-Turbo", "GLM-5.1", "GLM-5.1-Highspeed", "GLM-5", "GLM-5-Turbo", "GLM-4.7", "GLM-4.7-FlashX", "GLM-4.7-Flash", "GLM-4.6", "GLM-4.5-Air", "GLM-4.5", "GLM-4.6V", "GLM-4.6V-Flash", "GLM-4.6V-FlashX", "GLM-4.1V-Thinking-FlashX", "GLM-4.1V-Thinking-Flash", "GLM-4-FlashX-250414", "GLM-4-Flash-250414", "GLM-4V-Flash", "codegeex-4", "charglm-4", "emohaa"] },
  { id: "zai", name: "Z.ai", region: "cn", base: "https://api.z.ai/api/paas/v4",
    keyUrl: "https://z.ai/manage-apikey/apikey-list",
    logo: "icons/providers/zai.svg",
    models: ["GLM-5.3", "GLM-5.3-Flash", "glm-5.3-flashx", "GLM-5V-Turbo", "GLM-5.1", "GLM-5.1-Highspeed", "GLM-5", "GLM-5-Turbo", "GLM-4.7", "GLM-4.7-FlashX", "GLM-4.7-Flash", "GLM-4.6", "GLM-4.5-Air", "GLM-4.5", "GLM-4.6V", "GLM-4.6V-Flash", "GLM-4.6V-FlashX", "GLM-4.1V-Thinking-FlashX", "GLM-4.1V-Thinking-Flash", "GLM-4-FlashX-250414", "GLM-4-Flash-250414", "GLM-4V-Flash", "codegeex-4", "charglm-4", "emohaa"] },
  { id: "deepseek", name: "DeepSeek", region: "cn", base: "https://api.deepseek.com",
    keyUrl: "https://platform.deepseek.com/api_keys",
    logo: "icons/providers/deepseek.png",
    models: ["deepseek-flash", "deepseek-v4-pro"] },
  { id: "qwen", name: "通义千问 · 百炼", region: "cn", base: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    keyUrl: "https://bailian.console.aliyun.com/cn-beijing?tab=model",
    logo: "icons/providers/dashscope.png",
    models: ["qwen3.8-max", "qwen3.8-flash", "qwen3.7-max", "qwen3.7-plus", "qwen3.7-flash", "qwen3.6-plus", "qwen3.6-flash", "qwen3.5-plus", "qwen3.5-flash", "qwen3-max", "qwen-plus", "qwen-flash", "qwen3-vl-plus"] },
  { id: "kimi", name: "Kimi · 月之暗面", region: "cn", base: "https://api.moonshot.cn/v1",
    keyUrl: "https://platform.kimi.com/console/api-keys",
    logo: "icons/providers/kimi.png",
    models: ["kimi-k3.1-pro", "kimi-k3.1-pro-highspeed", "kimi-k3", "kimi-k2.7-code", "kimi-k2.6", "kimi-k2.7-code-highspeed", "k3", "k3-256k"] },
  { id: "doubao", name: "豆包 · 火山方舟", region: "cn", base: "https://ark.cn-beijing.volces.com/api/v3",
    keyUrl: "https://ark.volcengine.com/region:cn-beijing/apikey",
    logo: "icons/providers/volcengine.png",
    models: ["doubao-seed-evolving", "doubao-seed-2-1-pro-260915", "doubao-seed-2-1-lite-260915", "doubao-seed-2-1-turbo-260628"] },
  { id: "minimax", name: "MiniMax", region: "cn", base: "https://api.minimaxi.com/v1",
    keyUrl: "https://platform.minimaxi.com/console/access?tab=api-keys",
    logo: "icons/providers/minimax.png",
    models: ["MiniMax-M3.1-Flash", "MiniMax-M3", "MiniMax-M2.7", "MiniMax-M2.7-highspeed", "MiniMax-M2.5", "MiniMax-M2.5-highspeed"] },
  { id: "stepfun", name: "阶跃星辰", region: "cn", base: "https://api.stepfun.com/v1",
    keyUrl: "https://platform.stepfun.com/interface-key",
    logo: "icons/providers/stepfun.png",
    models: ["step-5-preview", "step-3.7-flash"] },
  { id: "hunyuan", name: "腾讯混元", region: "cn", base: "https://tokenhub.tencentmaas.com/v1",
    keyUrl: "https://console.cloud.tencent.com/tokenhub",
    logo: "icons/providers/tencent.png",
    models: ["hy3", "hy4-preview"] },
  { id: "siliconflow", name: "硅基流动", region: "cn", base: "https://api.siliconflow.cn/v1",
    keyUrl: "https://cloud.siliconflow.cn/account/ak",
    logo: "icons/providers/siliconflow.png",
    models: ["zai-org/GLM-5.3", "deepseek-ai/DeepSeek-V4-Flash", "moonshotai/Kimi-K2.7-Code"] },
  { id: "mimo", name: "小米 MiMo", region: "cn", base: "https://api.xiaomimimo.com/v1",
    keyUrl: "https://platform.xiaomimimo.com/",
    logo: "icons/providers/xiaomi-mimo.png",
    models: ["mimo-v2.6-pro", "mimo-v2.6-flash", "mimo-v2.5-pro", "mimo-v2.5"] },
  { id: "openai", name: "OpenAI", region: "intl", base: "https://api.openai.com/v1",
    keyUrl: "https://platform.openai.com/api-keys",
    logo: "icons/providers/openai.png",
    models: ["gpt-6-astra", "gpt-5.6-terra", "gpt-6.1-sol", "gpt-6.1-terra", "gpt-6-luna", "gpt-5.6-sol", "gpt-5.6-luna", "gpt-5.6", "gpt-5.4", "gpt-5.4-pro", "gpt-5.4-mini", "gpt-5.4-nano", "gpt-5.3-codex"] },
  { id: "claude", name: "Anthropic Claude", region: "intl", base: "https://api.anthropic.com/v1",
    keyUrl: "https://console.anthropic.com/settings/keys",
    logo: "icons/providers/anthropic.png",
    darkMark: true,   // 深色单色标: 深色主题下要垫白底才看得见,
    models: ["claude-fable-5-1", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5", "claude-opus-5", "claude-sonnet-5", "claude-haiku-4-5-20251001"] },
  { id: "grok", name: "xAI Grok", region: "intl", base: "https://api.x.ai/v1",
    keyUrl: "https://console.x.ai",
    logo: "icons/providers/xai.png",
    models: ["grok-build-0.1", "grok-4.7", "grok-4.6", "grok-4.3"] },
  { id: "gemini", name: "Google Gemini", region: "intl", base: "https://generativelanguage.googleapis.com/v1beta/openai/",
    icon: "gem",
    models: ["gemini-3-pro-preview", "gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.5-flash-lite"] },
  { id: "openrouter", name: "OpenRouter", region: "intl", base: "https://openrouter.ai/api/v1",
    keyUrl: "https://openrouter.ai/keys",
    logo: "icons/providers/openrouter.svg",
    models: ["minimax/minimax-m3.1-flash", "moonshotai/kimi-k3.1-pro", "anthropic/claude-fable-5.1", "openai/gpt-6-astra", "deepseek/deepseek-v4-pro", "moonshotai/kimi-k3", "z-ai/glm-5.3", "qwen/qwen3.8-max", "minimax/minimax-m3", "openai/gpt-6.1-sol", "openai/gpt-6-luna", "anthropic/claude-opus-5.5", "anthropic/claude-sonnet-5.5", "anthropic/claude-haiku-5.5", "x-ai/grok-4.7", "z-ai/glm-5.3-flashx", "xiaomi/mimo-v2.6-pro", "xiaomi/mimo-v2.6-flash", "openai/gpt-5.6-sol", "anthropic/claude-opus-5", "xiaomi/mimo-v2.5-pro", "x-ai/grok-4.6", "deepseek/deepseek-v4.1-flash", "qwen/qwen3.8-max-0902", "openai/gpt-5.6-terra", "openai/gpt-5.6-luna", "openai/gpt-5.6", "openai/gpt-5.4", "openai/gpt-5.4-pro", "openai/gpt-5.4-mini", "openai/gpt-5.4-nano", "openai/gpt-5.3-codex", "anthropic/claude-sonnet-5", "anthropic/claude-haiku-4.5", "anthropic/claude-opus-4.8", "anthropic/claude-opus-4.7", "anthropic/claude-opus-4.6", "anthropic/claude-opus-4.5", "anthropic/claude-sonnet-4.6", "anthropic/claude-sonnet-4.5"] },
  { id: "ollama", name: "Ollama", region: "local", base: "http://127.0.0.1:11434/v1",
    icon: "robot",
    noKey: true,   // 本机服务不需要密钥,
    models: [] },
  { id: "lmstudio", name: "LM Studio", region: "local", base: "http://localhost:1234/v1",
    icon: "box-in",
    noKey: true,   // 本机服务不需要密钥,
    models: [] }
];

export const REGION_LABEL = { cn: "prov.region.cn", intl: "prov.region.intl", local: "prov.region.local", custom: "prov.region.custom" };

export const findPreset = id => PROVIDER_CATALOG.find(p => p.id === id) || null;

const norm = s => String(s || "").trim().replace(/\/+$/, "").toLowerCase();
/* 按接口地址认出是哪一家(旧配置归档时用); 认不出返回 null */
export const findPresetByBase = base => PROVIDER_CATALOG.find(p => norm(p.base) === norm(base)) || null;

/* 这个地址是否需要 API Key —— 与后端 config.key_required 同一条规则: 本机端点不需要 */
export const keyRequired = base =>
  !/^https?:\/\/(127\.0\.0\.1|localhost|\[::1\]|0\.0\.0\.0|host\.docker\.internal)(:\d+)?(:?\/|$)/i.test(String(base || "").trim());

/* logo 的 HTML: 有品牌图标用图片, 没有的(ZCode 目录之外)用中性描边图标 */
export function logoHtml(entry, extra = "") {
  if (entry?.logo) {
    const dark = entry.darkMark ? " data-dark-mark" : "";
    return `<img class="mp-logo-img${extra}" src="${entry.logo}" alt="" width="16" height="16"${dark}>`;
  }
  return `<svg class="ic mp-logo-icon${extra}" aria-hidden="true"><use href="#i-${entry?.icon || "plus"}"/></svg>`;
}
