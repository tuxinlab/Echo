"""mem0 自定义 LLM Provider: 把记忆引擎的内部调用接入 Echo 模型网关约定.

为什么不用 mem0 内置的 openai provider:
- OpenAIConfig 默认 max_tokens=2000 —— GLM-5.3 这类强制思考模型的思考 token 会
  占用该配额, 导致抽取结果为空(Echo 在 V0.x 已踩过并修复的坑)
- 无 thinking 分级参数(Echo 统一用 utility 档)

本 Provider 与 GLM/DeepSeek/Ollama 等 OpenAI 兼容端点对齐:
- 不发送 max_tokens; thinking 等级可配(留空则不发, 兼容不支持思考的端点)
- 同步实现(mem0 在线程池中调用), 自带瞬时错误退避重试

注册方式: mem0 工厂按 provider 名查表, 此处注册 "echo" 名字,
MemoryConfig(llm={"provider": "echo", "config": {...}}) 即可启用。
"""
from __future__ import annotations

import logging
import time
from types import SimpleNamespace
from typing import Any

from mem0.llms.base import LLMBase

from ..llm.gateway import RETRYABLE

log = logging.getLogger("echo.memory.provider")

_RETRY_ATTEMPTS = 3


class EchoLLM(LLMBase):
    """OpenAI 兼容端点 + Echo 约定(thinking 分级/无 max_tokens/重试)."""

    def __init__(self, config: dict | None = None):
        c = dict(config or {})
        # 不调用 super().__init__: BaseLlmConfig 对参数白名单过严, 这里自管配置
        self.config = SimpleNamespace(
            model=c.get("model"),
            base_url=c.get("base_url"),
            api_key=c.get("api_key"),
            temperature=c.get("temperature", 0.2),
            thinking=c.get("thinking"),          # low|high|max|None
            timeout=c.get("timeout", 120),
        )

    # ---- 核心接口(mem0 在 to_thread 中同步调用) ---------------------------
    def generate_response(
        self,
        messages: list[dict],
        response_format=None,
        tools: list | None = None,
        tool_choice: str = "auto",
        **kwargs,
    ) -> Any:
        from openai import OpenAI

        client = OpenAI(base_url=self.config.base_url,
                        api_key=self.config.api_key or "empty",
                        timeout=self.config.timeout)
        params: dict[str, Any] = dict(
            model=self.config.model, messages=messages,
            temperature=self.config.temperature)
        if self.config.thinking:
            params["extra_body"] = {"thinking": {"type": self.config.thinking}}
        if response_format:
            params["response_format"] = response_format
        if tools:
            params["tools"] = tools
            params["tool_choice"] = tool_choice

        last_exc: Exception | None = None
        for attempt in range(_RETRY_ATTEMPTS):
            try:
                resp = client.chat.completions.create(**params)
            except RETRYABLE as e:
                last_exc = e
                if attempt == _RETRY_ATTEMPTS - 1:
                    raise
                wait = 1.5 ** attempt
                log.warning("mem0 LLM 调用瞬时失败(%s), %.1fs 后重试",
                            type(e).__name__, wait)
                time.sleep(wait)
            else:
                return self._parse(resp, tools)
        raise last_exc  # pragma: no cover

    @staticmethod
    def _parse(resp, tools) -> Any:
        msg = resp.choices[0].message
        if tools:
            out = {"content": msg.content, "tool_calls": []}
            for tc in (msg.tool_calls or []):
                out["tool_calls"].append({"name": tc.function.name,
                                          "arguments": tc.function.arguments})
            return out
        return msg.content or ""


def register_echo_provider() -> None:
    """把 EchoLLM 注册进 mem0 工厂(幂等).

    config 类填 dict: 工厂会执行 dict(**cfg) 后把结果原样传给 EchoLLM.__init__,
    从而绕开 BaseLlmConfig 的严格参数白名单。
    """
    from mem0.utils.factory import LlmFactory

    LlmFactory.provider_to_class.setdefault(
        "echo", ("echo.memory.provider.EchoLLM", dict))
