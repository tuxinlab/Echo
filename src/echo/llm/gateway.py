"""LLM 网关: OpenAI 兼容端点统一封装(流式/工具/视觉/嵌入).

针对思考型模型(GLM-5.3 等)的适配:
- thinking 分级: 主对话用 cfg.llm.thinking(默认 low), 内部工具型调用用 utility_thinking(low)
- 不设 max_tokens 上限(思考 token 会占用配额导致正文为空)
- 各家的字段名/取值不同(GLM 认 thinking.type=low, 方舟只认 enabled + reasoning_effort),
  网关按阶梯降级试错并记住成功的形态(见 llm.thinking)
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
from . import thinking as th

log = logging.getLogger("echo.llm")

RETRYABLE = (openai.RateLimitError, openai.APIConnectionError,
             openai.APITimeoutError, openai.InternalServerError)
RETRY_ATTEMPTS = 3
# 客户端缓存上限: 每个持有一个 httpx 连接池, 且 key 含 api_key(旧密钥不该长期留在内存).
# 8 家足够覆盖"会话级切换 + 常用供应商"; 超出按 FIFO 淘汰最早的.
_MAX_CLIENTS = 8


async def _aclose(client) -> None:
    """关掉一个 AsyncOpenAI 的连接池; 失败只记日志(淘汰是尽力而为)."""
    try:
        await client.close()
    except Exception as e:  # noqa: BLE001
        log.debug("关闭淘汰的客户端失败: %s", e)


def _close_soon(client) -> None:
    """在同步上下文(reload/淘汰)里尽力关闭, 没有事件循环时跳过.

    reload() 会在 config 保存路径里同步调用, 那里不一定有 running loop;
    用 ensure_future 会抛 RuntimeError。没有 loop 时直接跳过 ——
    对象会被 GC, 连接池随 httpx 的 __del__ 关闭."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    loop.create_task(_aclose(client))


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
        # 按 (base_url, api_key) 缓存客户端: 会话级模型切换会跨供应商, 只存一个会串台
        self._clients: dict[tuple[str, str], AsyncOpenAI] = {}
        self._embed_client: AsyncOpenAI | None = None
        # 思考参数的成功形态按端点记(type/effort/none): 不同家接受的字段名不同
        self._thinking_style: dict[str, str] = {}
        # 进程内累计用量(设置页展示)
        self.usage = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}

    # ---- clients ----------------------------------------------------
    @property
    def configured(self) -> bool:
        # 本机端点(Ollama / LM Studio)不需要密钥, 只要地址和模型齐了就算配置好
        return (bool(self.cfg.llm.base_url) and bool(self.cfg.llm.model)
                and (bool(self.cfg.llm.api_key) or not key_required(self.cfg.llm.base_url)))

    def reload(self) -> None:
        """配置变更后重建底层客户端(下次调用时按新 cfg 生成).

        不主动 close 旧客户端: 它们可能正被在途的流式请求使用 ——
        保存配置不该掐断一个正在生成的回复. 引用一断就交给 GC(httpx 的 __del__ 会关池).
        缓存淘汰时(见 client_for)才主动关: 那个客户端肯定没人在用."""
        self._clients.clear()
        self._embed_client = None
        self._thinking_style.clear()   # 换了端点, 思考参数的形态要重新试

    def client_for(self, base_url: str, api_key: str) -> AsyncOpenAI:
        """按端点取客户端. 会话级切换会跨供应商, 每家各缓存一个才算对.

        缓存设上限: 每个客户端持有一个 httpx 连接池, 且 key 里含 api_key ——
        不设限的话, 用户反复改密钥/切供应商会把旧连接(和旧密钥)一直留到重启.
        超限时淘汰最早插入的那个(FIFO; 访问频率本身很低, 不值得做精确 LRU)."""
        key = (base_url, api_key)
        c = self._clients.get(key)
        if c is None:
            if len(self._clients) >= _MAX_CLIENTS:
                old_key, old = next(iter(self._clients.items()))
                self._clients.pop(old_key, None)
                # 连接池不关会泄漏 socket; 关失败也无所谓(进程还活着, GC 兜底)
                _close_soon(old)
            c = AsyncOpenAI(base_url=base_url, api_key=api_key or "empty", timeout=180)
            self._clients[key] = c
        return c

    def client(self) -> AsyncOpenAI:
        return self.client_for(self.cfg.llm.base_url, self.cfg.llm.api_key)

    def conn_for(self, provider: str | None) -> tuple[str, str]:
        """这一轮该用哪个端点. provider 空/找不到/没配好 = 用全局平铺字段(当前默认那家)."""
        if not provider:
            return self.cfg.llm.base_url, self.cfg.llm.api_key
        prof = self.cfg.provider_conn(provider)
        if prof is None or not prof.base_url:
            return self.cfg.llm.base_url, self.cfg.llm.api_key
        if key_required(prof.base_url) and not prof.api_key:
            return self.cfg.llm.base_url, self.cfg.llm.api_key
        return prof.base_url, prof.api_key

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
        """档位原值的归一化('' / off 系 → None = 不发该参数)."""
        if thinking is not None:
            lvl = thinking
        elif utility:
            lvl = self.cfg.llm.utility_thinking
        else:
            lvl = self.cfg.llm.thinking
        return th.normalize(lvl)

    async def _create(self, *, stream: bool, utility: bool, thinking: str | None,
                      provider: str | None = None, **kwargs) -> Any:
        """统一入口: thinking 参数注入 + 各家形态降级 + 瞬时错误重试.

        思考参数的形态因厂商而异(GLM: thinking.type=low / 方舟: enabled + reasoning_effort
        / DeepSeek: 都不认), 这里按阶梯试到被接受为止, 并记住成功的形态, 后续调用不再试错。
        provider 给了就用那家的连接(会话级切换), 否则用全局默认那家。"""
        lvl = self._thinking_level(thinking, utility)
        base_url, api_key = self.conn_for(provider)
        base_kwargs = dict(kwargs)
        if stream:
            base_kwargs["stream"] = True

        async def call(style: str, with_usage_opt: bool = False):
            kw = dict(base_kwargs)
            kw.update(th.kwargs_for(style, lvl))
            if with_usage_opt:
                kw["stream_options"] = {"include_usage": True}
            return await _with_retry(
                lambda: self.client_for(base_url, api_key).chat.completions.create(**kw),
                hint=base_url)

        async def attempt(style: str):
            """先带 stream_options 要 usage; 端点不认就退一步重发(usage 靠字符粗估)."""
            try:
                return await call(style, with_usage_opt=stream)
            except openai.BadRequestError as e:
                if not stream or ("stream_options" not in str(e) and "usage" not in str(e)):
                    raise
                return await call(style)

        learned = self._thinking_style.get(base_url)
        styles = th.styles_for(lvl, learned)
        for i, style in enumerate(styles):
            try:
                resp = await attempt(style)
            except openai.BadRequestError as e:
                # 只有"这个思考参数我不认"才降级, 别的 400(模型名/参数错)照常抛给用户
                if i == len(styles) - 1 or not th.is_rejected(str(e), style, lvl):
                    raise
                log.info("端点不接受思考参数形态 %s, 换下一种", style)
                continue
            if style != learned:
                log.info("思考参数形态确定为 %s", style)
                self._thinking_style[base_url] = style
            return resp

    def _track(self, usage) -> None:
        if usage:
            self.usage["calls"] += 1
            self.usage["prompt_tokens"] += getattr(usage, "prompt_tokens", 0) or 0
            self.usage["completion_tokens"] += getattr(usage, "completion_tokens", 0) or 0

    # ---- chat -------------------------------------------------------
    async def astream(self, messages: list, tools: list | None = None,
                      model: str | None = None, temperature: float | None = None,
                      thinking: str | None = None,
                      provider: str | None = None) -> AsyncIterator[dict]:
        """流式对话. 依次产出 {"type":"delta","text":...}, 最后产出
        {"type":"end","content":..., "tool_calls":[...], "finish_reason":...}.

        provider 给了就走那家的连接与模型(会话级切换), 否则走全局默认那家。"""
        prof = self.cfg.provider_conn(provider) if provider else None
        kwargs: dict[str, Any] = dict(
            model=model or (prof.model if prof else "") or self.cfg.llm.model,
            messages=messages,
            temperature=self.cfg.llm.temperature if temperature is None else temperature,
        )
        if tools:
            kwargs["tools"] = tools

        # 中转站/上游抽风的常见形态: 流开了、中途塞一个 error 事件断流(如
        # "SSE 流在收到 response.completed 前关闭")。一行未吐时整条重拉
        # (抽风通常第二次就好); 已经吐过字就不重试, 避免重复输出。
        for attempt in range(3):
            stream = await self._create(stream=True, utility=False, thinking=thinking,
                                        provider=provider, **kwargs)
            content_parts: list[str] = []
            calls: dict[int, dict] = {}
            finish = None
            usage = None
            completed = False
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
                completed = True
                break   # 正常走完, 不再重试
            except openai.APIError as e:
                if content_parts or calls or attempt == 2:
                    raise RuntimeError(
                        f"模型流中断(上游断流), 已保留部分回复, 请重试: {e}") from e
                log.warning("模型流中断且无输出(%s), 重试 %d/2", e, attempt + 1)
                await stream.close()
                await asyncio.sleep(1.0)
            finally:
                # 调用方提前退出(用户点停止/客户端断开)时 GeneratorExit 会从 yield 处抛出,
                # 上面的 except 接不到 —— 用 finally 兜住, 别让上游连接挂到 GC.
                # 正常走完/重试路径已自行处理, completed 为真时不必再关.
                if not completed:
                    try:
                        await stream.close()
                    except Exception:  # noqa: BLE001  关不上也不能挡住退出
                        pass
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
                       thinking: str | None = None,
                       provider: str | None = None) -> str:
        """非流式(内部调用: 抽取/合并/反思/摘要/简报). 默认 low 思考."""
        prof = self.cfg.provider_conn(provider) if provider else None
        kwargs: dict[str, Any] = dict(
            model=model or (prof.model if prof else "") or self.cfg.llm.model,
            messages=messages,
            temperature=temperature,
        )
        if max_tokens:
            kwargs["max_tokens"] = max_tokens
        resp = await self._create(stream=False, utility=True, thinking=thinking,
                                  provider=provider, **kwargs)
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
