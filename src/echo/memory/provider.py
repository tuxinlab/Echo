"""mem0 自定义 LLM Provider: 把记忆引擎的内部调用接入 Echo 模型网关约定.

为什么不用 mem0 内置的 openai provider:
- OpenAIConfig 默认 max_tokens=2000 —— GLM-5.3 这类强制思考模型的思考 token 会
  占用该配额, 导致抽取结果为空(Echo 在 V0.x 已踩过并修复的坑)
- 无 thinking 分级参数(Echo 统一用 utility 档)

本 Provider 与 GLM/DeepSeek/Ollama 等 OpenAI 兼容端点对齐:
- 不发送 max_tokens; thinking 等级可配(留空则不发, 兼容不支持思考的端点)
- 同步实现(mem0 在线程池中调用), 自带瞬时错误退避重试

接入方式: mem0 的 LLM 配置校验器只认内置 provider 白名单,
因此由 Mem0Backend 构建后用 EchoLLM 实例整体替换 mem0.llm。
"""
from __future__ import annotations

import logging
import time
from types import SimpleNamespace
from typing import Any

import openai
from mem0.llms.base import LLMBase

from ..llm import thinking as th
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
        self._client = None   # 惰性建一次复用: mem0 一轮抽取/合并要打多次 LLM,
        # 每次都新建客户端就是每次重付 TCP+TLS 握手
        self._thinking_style: str | None = None   # 端点接受的思考参数形态(试一次就记住)

    def _openai(self):
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(base_url=self.config.base_url,
                                  api_key=self.config.api_key or "empty",
                                  timeout=self.config.timeout)
        return self._client

    # ---- 核心接口(mem0 在 to_thread 中同步调用) ---------------------------
    def generate_response(
        self,
        messages: list[dict],
        response_format=None,
        tools: list | None = None,
        tool_choice: str = "auto",
        **kwargs,
    ) -> Any:
        client = self._openai()
        params: dict[str, Any] = dict(
            model=self.config.model, messages=messages,
            temperature=self.config.temperature)
        if response_format:
            params["response_format"] = response_format
        if tools:
            params["tools"] = tools
            params["tool_choice"] = tool_choice

        level = th.normalize(self.config.thinking)
        last_exc: Exception | None = None
        for attempt in range(_RETRY_ATTEMPTS):
            try:
                resp = self._request(client, params, level)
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

    def _request(self, client, params: dict, level: str | None):
        """带上思考参数发一次; 端点不认就按形态阶梯往下退(与网关同一套规则)."""
        styles = th.styles_for(level, self._thinking_style)
        for i, style in enumerate(styles):
            try:
                resp = client.chat.completions.create(
                    **params, **th.kwargs_for(style, level))
            except openai.BadRequestError as e:
                if i == len(styles) - 1 or not th.is_rejected(str(e), style, level):
                    raise
            else:
                self._thinking_style = style
                return resp
        raise AssertionError("unreachable")  # pragma: no cover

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
