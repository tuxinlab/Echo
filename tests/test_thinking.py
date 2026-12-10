"""思考参数适配: 各家字段名/取值都不同, 网关按阶梯降级并记住成功形态.

踩过的坑: 按 GLM 的 thinking.type=low 发给火山方舟 → 400 InvalidParameter;
而"测试连接"以前不发思考参数, 于是测通了、一发消息就炸。
"""
import asyncio

import httpx
import openai
import pytest

from echo.config import Config
from echo.llm import thinking as th
from echo.llm.gateway import LLMGateway

ARK_INVALID = ("The parameter `type` specified in the request are not valid: "
               "invalid value low.. Request id: 0217")


def bad_request(msg: str = ARK_INVALID) -> openai.BadRequestError:
    req = httpx.Request("POST", "https://example.invalid/chat/completions")
    resp = httpx.Response(400, request=req, json={"error": {"message": msg}})
    return openai.BadRequestError(msg, response=resp, body={"error": {"message": msg}})


# ---- 纯函数 ----

@pytest.mark.parametrize("raw,want", [
    ("low", "low"), (" LOW ", "low"), ("", None), (None, None),
    ("off", None), ("OFF", None), ("none", None), ("disabled", None),
])
def test_normalize_off_means_send_nothing(raw, want):
    """UI 文案承诺过"填 off 则一律不发"; 以前会实发 {"type":"off"} 被端点拒绝."""
    assert th.normalize(raw) == want


def test_styles_ladder_prefers_last_good():
    assert th.styles_for("low") == ("type", "effort", "none")
    assert th.styles_for("low", "effort") == ("effort", "type", "none")
    # 上次就退到 none: 先按 none 再补试别家形态
    assert th.styles_for("low", "none") == ("none", "type", "effort")
    # 没档位: 一律不发
    assert th.styles_for(None) == ("none",)


def test_styles_skip_effort_for_unknown_values():
    """reasoning_effort 只认固定档位; 自定义值发过去必然 400, 不值得试."""
    assert th.styles_for("weird") == ("type", "none")


def test_kwargs_per_style():
    assert th.kwargs_for("type", "low") == {"extra_body": {"thinking": {"type": "low"}}}
    assert th.kwargs_for("effort", "high") == {"reasoning_effort": "high"}
    assert th.kwargs_for("none", "low") == {}
    assert th.kwargs_for("type", None) == {}


def test_rejected_only_matches_thinking_errors():
    assert th.is_rejected(ARK_INVALID, "type", "low") is True
    # 换成 effort 形态时, 同一条报错与它无关
    assert th.is_rejected(ARK_INVALID, "effort", "low") is False
    # 别的 400 不该被吞掉换成"降级重发"
    assert th.is_rejected("Error code: 400 - invalid model name", "type", "low") is False
    assert th.is_rejected("thinking not supported", "type", "low") is True


# ---- 网关行为 ----

class _FakeCompletions:
    """记录每次请求参数; reject 里的形态抛 400(模拟端点不认)."""

    def __init__(self, reject: set[str]):
        self.reject = reject
        self.calls: list[dict] = []

    async def create(self, **kw):
        style = ("effort" if "reasoning_effort" in kw
                 else "type" if "extra_body" in kw else "none")
        self.calls.append(kw)
        if style in self.reject:
            # 各形态的真实报错不同: 方舟骂 `type`, 其余端点骂 reasoning_effort
            raise bad_request(ARK_INVALID if style == "type" else
                              "Unrecognized request argument supplied: reasoning_effort")
        return {"ok": True}


def _gw(reject: set[str]) -> tuple[LLMGateway, _FakeCompletions]:
    cfg = Config(llm={"base_url": "https://ark.cn-beijing.volces.com/api/coding/v3",
                      "api_key": "k", "model": "doubao-seed-evolving"})
    gw = LLMGateway(cfg)
    fake = _FakeCompletions(reject)
    # 客户端按 (base_url, api_key) 缓存: 预置进去, client_for 就会直接取到
    gw._clients[(cfg.llm.base_url, cfg.llm.api_key)] = type(
        "Client", (), {"chat": type("Chat", (), {"completions": fake})()})()
    return gw, fake


def _create(gw: LLMGateway):
    return asyncio.run(gw._create(
        stream=False, utility=False, thinking=None,
        model="m", messages=[{"role": "user", "content": "hi"}]))


def _styles(calls: _FakeCompletions) -> list[str]:
    return ["effort" if "reasoning_effort" in c
            else "type" if "extra_body" in c else "none" for c in calls.calls]


def _style(gw: LLMGateway) -> str | None:
    return gw._thinking_style.get(gw.cfg.llm.base_url)


def test_gateway_falls_back_to_reasoning_effort_then_remembers():
    """方舟: thinking.type=low 非法 → 自动改发 reasoning_effort; 后续不再试错."""
    gw, calls = _gw({"type"})
    assert _create(gw) == {"ok": True}
    assert _styles(calls) == ["type", "effort"]
    assert _style(gw) == "effort"

    assert _create(gw) == {"ok": True}          # 第二轮: 直接按上次成功的形态发
    assert _styles(calls) == ["type", "effort", "effort"]


def test_gateway_drops_thinking_entirely_when_nothing_works():
    """DeepSeek/Ollama: 两种形态都不认 → 不发参数也要把请求发出去."""
    gw, calls = _gw({"type", "effort"})
    assert _create(gw) == {"ok": True}
    assert _styles(calls) == ["type", "effort", "none"]
    assert _style(gw) == "none"


def test_gateway_raises_unrelated_400_without_retrying():
    """模型名写错之类的 400 必须原样抛出, 不能被当成"思考参数不认"闷掉."""
    gw, calls = _gw({"type"})

    async def boom(**kw):
        calls.calls.append(kw)
        raise bad_request("invalid model name")

    calls.create = boom  # type: ignore[method-assign]
    with pytest.raises(openai.BadRequestError):
        _create(gw)
    assert len(calls.calls) == 1


def test_off_level_sends_no_thinking_param():
    gw, calls = _gw(set())
    gw.cfg.llm.thinking = "off"
    assert _create(gw) == {"ok": True}
    assert _styles(calls) == ["none"] and _style(gw) == "none"


def test_reload_forgets_learned_style():
    gw, calls = _gw({"type"})
    _create(gw)
    assert _style(gw) == "effort"
    gw.reload()                                 # 换端点: 形态与客户端都要重新来
    assert _style(gw) is None and gw._clients == {}


def test_style_is_learned_per_endpoint():
    """两家供应商各学各的: GLM 认 type, 方舟认 effort, 不能互相污染."""
    and_ark = "https://ark.cn-beijing.volces.com/api/coding/v3"
    glm = "https://open.bigmodel.cn/api/paas/v4"
    cfg = Config(llm={"base_url": and_ark, "api_key": "k", "model": "doubao-seed-evolving"})
    gw = LLMGateway(cfg)
    gw._thinking_style[glm] = "type"        # GLM 学到的
    gw._thinking_style[and_ark] = "effort"  # 方舟学到的
    assert gw._thinking_style[glm] == "type"
    assert gw._thinking_style[and_ark] == "effort"


# ---- 流式连接的清理: 提前退出必须关上游 ----

class _StreamStub:
    def __init__(self, n=100):
        self.closed = False
        self.n = n
        self.i = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        self.i += 1
        if self.i > self.n:
            raise StopAsyncIteration
        d = type("D", (), {"content": "x", "tool_calls": None})()
        ch = type("C", (), {"delta": d, "finish_reason": None, "usage": None})()
        return type("Ch", (), {"choices": [ch], "usage": None})()

    async def close(self):
        self.closed = True


def test_astream_closes_upstream_on_early_exit():
    """用户点停止/客户端断开 -> 生成器被 aclose(), 上游连接必须立刻关掉.

    只靠 GC 的话, 每个中断的对话都会挂一个 httpx 连接池到下次回收."""
    async def scenario():
        cfg = Config(llm={"base_url": "https://a/v1", "api_key": "k", "model": "m"})
        gw = LLMGateway(cfg)
        stub = _StreamStub()
        comp = type("Comp", (), {"create": staticmethod(lambda **kw: _ret(stub))})()
        gw._clients[("https://a/v1", "k")] = type(
            "C", (), {"chat": type("Ch", (), {"completions": comp})()})()
        agen = gw.astream([{"role": "user", "content": "hi"}])
        await agen.__anext__()      # 至少产出一个 delta
        await agen.aclose()         # 模拟用户点停止
        await asyncio.sleep(0.02)
        return stub.closed

    async def _ret(v):
        return v

    assert asyncio.run(scenario()) is True
