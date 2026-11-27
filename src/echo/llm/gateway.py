"""LLM 网关: OpenAI 兼容端点统一封装(流式/工具/视觉/嵌入).

针对思考型模型(GLM-5.3 等)的适配:
- thinking 分级: 主对话用 cfg.llm.thinking(默认 low), 内部工具型调用用 utility_thinking(low)
- 不设 max_tokens 上限(思考 token 会占用配额导致正文为空)
- 对不支持 thinking 参数的端点(DeepSeek/Ollama)自动降级重试
- 瞬时错误(限流/超时/5xx)指数退避重试
"""
from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import numpy as np
import openai
from openai import AsyncOpenAI

from ..config import Config, key_required

log = logging.getLogger("echo.llm")

RETRYABLE = (openai.RateLimitError, openai.APIConnectionError,
             openai.APITimeoutError, openai.InternalServerError)
RETRY_ATTEMPTS = 3


async def _with_retry(factory, attempts: int = RETRY_ATTEMPTS, hint: str = ""):
    for i in range(attempts):
        try:
            return await factory()
        except RETRYABLE as e:
            if i == attempts - 1:
                # 连接类失败单独翻译: "Connection error." 不告诉用户该去看哪里
                if isinstance(e, openai.APIConnectionError):
                    raise RuntimeError(
                        f"连不上模型端点 ({hint or '未配置地址'})"
                        " —— 请到 设置→模型 检查地址与网络") from e
                raise
            wait = 1.5 ** i
            log.warning("LLM 调用瞬时失败(%s), %.1fs 后重试 %d/%d",
                        type(e).__name__, wait, i + 1, attempts - 1)
            await asyncio.sleep(wait)


class LLMGateway:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._client: AsyncOpenAI | None = None
        self._embed_client: AsyncOpenAI | None = None
        # 进程内累计用量(设置页展示)
        self.usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}

    # ---- clients ----------------------------------------------------
    @property
    def configured(self) -> bool:
        # 本机端点(Ollama / LM Studio)不需要密钥, 只要地址和模型齐了就算配置好
        return (bool(self.cfg.llm.base_url) and bool(self.cfg.llm.model)
                and (bool(self.cfg.llm.api_key) or not key_required(self.cfg.llm.base_url)))

    def reload(self) -> None:
        """配置变更后重建底层客户端(下次调用时按新 cfg 生成)."""
        self._client = None
        self._embed_client = None

    def client(self) -> AsyncOpenAI:
        if self._client is None:
            self._client = AsyncOpenAI(
                base_url=self.cfg.llm.base_url,
                api_key=self.cfg.llm.api_key or "empty",
                timeout=180,
            )
        return self._client

    def embed_client(self) -> AsyncOpenAI:
        if self._embed_client is None:
            e = self.cfg.embedding
            self._embed_client = AsyncOpenAI(
                base_url=e.base_url or self.cfg.llm.base_url,
                api_key=e.api_key or self.cfg.llm.api_key or "empty",
                timeout=60,
            )
        return self._embed_client

    # ---- 请求组装 ------------------------------------------------------
    def _thinking_level(self, thinking: str | None, utility: bool) -> str | None:
        if thinking is not None:
            lvl = thinking
        elif utility:
            lvl = self.cfg.llm.utility_thinking
        else:
            lvl = self.cfg.llm.thinking
        return lvl or None

    async def _create(self, *, stream: bool, utility: bool, thinking: str | None,
                      **kwargs) -> Any:
        """统一入口: thinking 参数注入 + 不支持端点降级 + 瞬时错误重试."""
        lvl = self._thinking_level(thinking, utility)
        base_kwargs = dict(kwargs)
        if stream:
            base_kwargs["stream"] = True

        async def call(with_thinking: bool, with_usage_opt: bool = False):
            kw = dict(base_kwargs)
            if with_thinking and lvl:
                kw["extra_body"] = {"thinking": {"type": lvl}}
            if with_usage_opt:
                kw["stream_options"] = {"include_usage": True}
            return await _with_retry(lambda: self.client().chat.completions.create(**kw),
                                     hint=self.cfg.llm.base_url)

        try:
            if stream:
                # include_usage 不该跟 thinking 挂钩: thinking 配成 ""(DeepSeek/Ollama 的
                # 推荐配法)或端点不支持而降级时, 流式响应一样要拿 usage —— 否则这两类
                # 配置的用量统计静默失效, prompt_tokens 恒 0
                try:
                    return await call(True, with_usage_opt=True)
                except openai.BadRequestError as e:
                    msg = str(e)
                    if "stream_options" not in msg and "usage" not in msg:
                        raise
                    return await call(True)  # 端点不支持 stream_options
            return await call(bool(lvl))
        except openai.BadRequestError as e:
            if lvl and ("thinking" in str(e).lower() or "思考" in str(e) or "1210" in str(e)):
                log.info("端点不支持 thinking 参数, 已降级为默认模式")
                # 降级重试同样要 usage(仅流式带 stream_options, 非流式带了会二次 400)
                return await call(False, with_usage_opt=stream)
            raise

    def _track(self, usage) -> None:
        if usage:
            self.usage["calls"] += 1
            self.usage["prompt_tokens"] += getattr(usage, "prompt_tokens", 0) or 0
            self.usage["completion_tokens"] += getattr(usage, "completion_tokens", 0) or 0

    # ---- chat -------------------------------------------------------
    async def astream(self, messages: list, tools: list | None = None,
                      model: str | None = None, temperature: float | None = None,
                      thinking: str | None = None) -> AsyncIterator[dict]:
        """流式对话. 依次产出 {"type":"delta","text":...}, 最后产出
        {"type":"end","content":..., "tool_calls":[...], "finish_reason":...}."""
        kwargs: dict[str, Any] = dict(
            model=model or self.cfg.llm.model,
            messages=messages,
            temperature=self.cfg.llm.temperature if temperature is None else temperature,
        )
        if tools:
            kwargs["tools"] = tools

        # 中转站/上游抽风的常见形态: 流开了、中途塞一个 error 事件断流(如
        # "SSE 流在收到 response.completed 前关闭")。一行未吐时整条重拉
        # (抽风通常第二次就好); 已经吐过字就不重试, 避免重复输出。
        for attempt in range(3):
            stream = await self._create(stream=True, utility=False, thinking=thinking, **kwargs)
            content_parts: list[str] = []
            calls: dict[int, dict] = {}
            finish = None
            usage = None
            try:
                async for chunk in stream:
                    if getattr(chunk, "usage", None):
                        usage = chunk.usage
                    if not chunk.choices:
                        continue
                    choice = chunk.choices[0]
                    d = choice.delta
                    if d is not None and d.content:
                        content_parts.append(d.content)
                        yield {"type": "delta", "text": d.content}
                    if d is not None and d.tool_calls:
                        for tc in d.tool_calls:
                            acc = calls.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                            if tc.id:
                                acc["id"] = tc.id
                            if tc.function and tc.function.name:
                                acc["name"] += tc.function.name
                            if tc.function and tc.function.arguments:
                                acc["args"] += tc.function.arguments
                    if choice.finish_reason:
                        finish = choice.finish_reason
                break   # 正常走完, 不再重试
            except openai.APIError as e:
                if content_parts or calls or attempt == 2:
                    raise RuntimeError(
                        f"模型流中断(上游断流), 已保留部分回复, 请重试: {e}") from e
                log.warning("模型流中断且无输出(%s), 重试 %d/2", e, attempt + 1)
                await stream.close()
                await asyncio.sleep(1.0)
        if usage is None:
            # 端点未返回 usage 时按字符粗估(中文 ~2 char/token)
            usage_est = len("".join(content_parts)) // 2
            self.usage["calls"] += 1
            self.usage["completion_tokens"] += usage_est
        else:
            self._track(usage)
        yield {
            "type": "end",
            "content": "".join(content_parts),
            "tool_calls": [calls[i] for i in sorted(calls)],
            "finish_reason": finish,
        }

    async def complete(self, messages: list, model: str | None = None,
                       temperature: float = 0.3, max_tokens: int | None = None,
                       thinking: str | None = None) -> str:
        """非流式(内部调用: 抽取/合并/反思/摘要/简报). 默认 low 思考."""
        kwargs: dict[str, Any] = dict(
            model=model or self.cfg.llm.model,
            messages=messages,
            temperature=temperature,
        )
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        resp = await self._create(stream=False, utility=True, thinking=thinking, **kwargs)
        self._track(getattr(resp, "usage", None))
        msg = resp.choices[0].message
        return msg.content or ""

    # ---- vision -----------------------------------------------------
    def vision_ok(self, mimes: list) -> bool:
        # 2026 年主流模型原生多模态: 有图就走图, 不再要求单独配置视觉模型;
        # vision_model 只作"主模型纯文本 + 挂专用视觉模型"组合的高级覆盖(可空=用主模型)
        return any(m.startswith("image/") for m in mimes)

    @staticmethod
    async def image_data_url(path: str | Path, mime: str) -> str:
        # 附件上限 20MB, 同步读盘 + base64 编码会卡住事件循环几百毫秒,
        # 期间所有 SSE 流/WS 心跳/调度器停摆 —— 挪到线程里跑
        b64 = await asyncio.to_thread(
            lambda: base64.b64encode(Path(path).read_bytes()).decode())
        return f"data:{mime};base64,{b64}"

    # ---- embeddings -------------------------------------------------
    async def embed(self, texts: list) -> list | None:
        """返回归一化向量; 未配置或失败返回 None(调用方回退 FTS)."""
        if not self.cfg.embedding_ready or not texts:
            return None
        try:
            resp = await _with_retry(lambda: self.embed_client().embeddings.create(
                model=self.cfg.embedding.model, input=texts))
            vecs = []
            for item in resp.data:
                v = np.asarray(item.embedding, dtype=np.float32)
                n = np.linalg.norm(v)
                vecs.append(v / n if n > 0 else v)
            return vecs
        except Exception as e:  # noqa: BLE001
            log.warning("embedding 调用失败, 回退关键词检索: %s", e)
            return None

    async def embed_one(self, text: str):
        vecs = await self.embed([text])
        return vecs[0] if vecs else None
