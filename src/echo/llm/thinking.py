"""思考参数适配: 同一个档位值, 各家要的字段名和取值都不一样.

实测(2026-12):
- 智谱 GLM: ``extra_body.thinking.type = low|high|max``
- 火山方舟(doubao 等): ``thinking.type`` 只认 ``enabled|disabled``, 档位走
  ``reasoning_effort = minimal|low|medium|high|max``
- OpenAI 系: 同上, 用 ``reasoning_effort``
- DeepSeek / Ollama: 两个都不认, 发了就 400

网关因此不猜厂商, 按阶梯逐级试: 先按 GLM 形态发; 被拒就换 ``reasoning_effort``;
再被拒就不发。某一形态成功后由调用方记住, 后续调用不再试错(见 LLMGateway._thinking_style)。
"""
from __future__ import annotations

# 这些值等价于"不发思考参数"(UI 文案承诺过 off 一律不发)
_OFF = {"", "off", "none", "no", "disable", "disabled", "false", "0"}

# reasoning_effort 认得的档位; 其它自定义值不值得试这一档(必然 400)
EFFORT_LEVELS = {"minimal", "low", "medium", "high", "max"}

# 各家实际认的档位(给前端选择器列选项用 —— 送错的值网关只能静默退化到"不发")
_GLM_HOSTS = ("open.bigmodel.cn", "api.z.ai")
GLM_LEVELS = ("", "low", "high", "max")            # thinking.type = low|high|max
EFFORT_SUBSET = ("", "low", "medium", "high", "max")   # reasoning_effort


def levels_for(base_url: str) -> tuple[str, ...]:
    """这个端点支持哪些档位(空串 = 不发/端点默认). 认不出主机名就按通用档位给."""
    from urllib.parse import urlsplit

    try:
        host = (urlsplit(base_url or "").hostname or "").lower()
    except ValueError:
        host = ""
    if any(host == h or host.endswith("." + h) for h in _GLM_HOSTS):
        return GLM_LEVELS
    return EFFORT_SUBSET


def normalize(level: str | None) -> str | None:
    """去掉空白/大小写差异, 并把 off 系的值收敛成 None(不发参数)."""
    v = (level or "").strip().lower()
    return None if v in _OFF else v


def styles_for(level: str | None, preferred: str | None = None) -> tuple[str, ...]:
    """要试的形态阶梯. preferred = 上次成功的形态, 提到最前(失败时仍能继续往下退)."""
    if not level:
        return ("none",)
    ladder = ["type"]
    if level in EFFORT_LEVELS:
        ladder.append("effort")
    ladder.append("none")
    if preferred in ladder:
        ladder.remove(preferred)
        ladder.insert(0, preferred)
    return tuple(ladder)


def kwargs_for(style: str, level: str | None) -> dict:
    """某一形态对应的请求参数(空 dict = 不发)."""
    if not level:
        return {}
    if style == "type":
        return {"extra_body": {"thinking": {"type": level}}}
    if style == "effort":
        return {"reasoning_effort": level}
    return {}


def is_rejected(text: str, style: str, level: str | None) -> bool:
    """400 是不是"这个思考参数我不认"引起的 —— 认出来才降级, 别把别的错吞了.

    方舟的原文形如: The parameter `type` specified in the request are not valid:
    invalid value low. —— 里面没有 "thinking" 字样, 只能靠 type + invalid + 档位值认。
    """
    if not level or style == "none":
        return False
    t = (text or "").lower()
    if "thinking" in t or "思考" in t or "1210" in t:
        return True
    if style == "effort" and "reasoning_effort" in t:
        return True
    return style == "type" and "type" in t and "invalid" in t and level in t
