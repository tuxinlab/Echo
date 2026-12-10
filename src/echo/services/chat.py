"""对话服务: 一次对话的完整用例编排.

流程: 取历史 → 落用户消息 → 链接摄取 → 组装上下文(agent.ContextBuilder)
→ AgentLoop 工具循环(事件透传) → 情绪剥离 → 持久化 → 后台记忆抽取/滚动压缩。
客户端中断/LLM 异常时, 已流出的部分回复兜底落库, 不丢内容。
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging

from ..agent import AgentLoop, ContextBuilder, ToolRegistry, strip_emotion
from ..agent.compaction import maybe_compact
from ..config import Config
from ..db import Message, Session_, new_id, now
from ..llm import LLMGateway
from .ingest import ingest_urls

log = logging.getLogger("echo.chat")


class ChatService:
    def __init__(self, cfg: Config, gateway: LLMGateway, memory, sessionmaker, hub=None):
        self.cfg = cfg
        self.gw = gateway
        self.memory = memory
        self.sm = sessionmaker
        self.context = ContextBuilder(cfg, memory, sessionmaker, gateway=gateway)
        # hub 供捏宠工具广播热切换(T51); None = 工具能力降级为明确报错
        self.tools = ToolRegistry(memory, sessionmaker, cfg=cfg, hub=hub)
        self.loop = AgentLoop(gateway, self.tools)
        self._bg: set[asyncio.Task] = set()  # 持引用防后台抽取任务被 GC

    def _spawn_bg(self, coro) -> None:
        """后台任务统一出口。异常必须留日志: 落在这条路上的有半截回复兜底落库、
        记忆抽取、滚动压缩 —— SQLite busy / 磁盘满时写失败, 静默丢弃等于
        「中断也落库」「对话沉淀记忆」这两条保证在最需要的错误路径上失效。"""
        task = asyncio.create_task(coro)
        self._bg.add(task)

        def _done(t: asyncio.Task) -> None:
            self._bg.discard(t)
            if t.cancelled():
                return
            exc = t.exception()
            if exc is not None:
                log.error("后台任务失败: %s", exc, exc_info=exc)
        task.add_done_callback(_done)

    # 上下文/工具的兼容出口(路由层也用)
    async def build_system(self, session_id: str, user_text: str) -> str:
        return await self.context.build_system(session_id, user_text)

    async def execute_tool(self, name: str, args: dict,
                           message_id: str | None = None) -> dict:
        return await self.tools.execute(name, args, message_id)

    # ---- 主流程 -------------------------------------------------------
    async def stream_chat(self, session_id: str, user_text: str,
                          attachments: list[dict] | None = None,
                          session_title: str = "",
                          provider: str = "", model: str = "", thinking: str = ""):
        """产出 SSE 事件 dict. 附件元素: {id,name,mime,path}.
        用户/助手消息的持久化都在本方法内完成.
        session_title 由路由层带上(标题只在后端, 前端无从得知): 前端落地时
        同步标题栏, 不然整个流期间中间栏都挂着「新对话」而侧栏已高亮真会话.
        provider/model/thinking = 这个会话自己的模型选择(空 = 用全局默认)."""
        yield {"type": "session", "session_id": session_id, "title": session_title}

        # 先取历史再落本条用户消息, 保证本条不重复进入上下文
        history = await self.context.history(session_id)
        att_meta = [{"id": a["id"], "mime": a["mime"]} for a in (attachments or [])] or None
        async with self.sm() as s, s.begin():
            user_msg = Message(session_id=session_id, role="user",
                               content=user_text, attachments=att_meta)
            s.add(user_msg)
            await s.flush()
            user_ts = user_msg.created_at
            user_mid = user_msg.id  # 抽取的记忆回链来源消息(T30)

        # 链接摄取: 抓正文+低档摘要, 注入上下文并存为情景记忆
        link_notes = ""
        if user_text and "http" in user_text.lower():
            yield {"type": "status", "text": "正在读取链接…"}
            try:
                links = await ingest_urls(self.gw, user_text, cfg=self.cfg)
            except Exception as e:  # noqa: BLE001
                log.info("链接摄取失败: %s", e)
                links = []
            for link in links:
                link_notes += (f"\n[已收录链接 {link['title']}] {link['url']}\n"
                               f"摘要: {link['summary']}")
                try:
                    await self.memory.agent_remember(
                        f"用户收藏的链接: {link['title']} — {link['summary']}", "episode", 6)
                except Exception as e:  # noqa: BLE001
                    log.warning("链接记忆写入失败: %s", e)

        msgs: list[dict] = [{"role": "system",
                             "content": await self.context.build_system(session_id, user_text)}]
        for m in history:
            item = self.context.history_item(m)
            if item:
                msgs.append(item)

        mimes = [a["mime"] for a in (attachments or [])]
        vision_used = False
        # 会话选了别家时不能套当前那家的 vision_model(它是给全局默认那家配的)
        cross_provider = bool(provider) and provider != self.cfg.llm.provider
        if attachments and self.gw.vision_ok(mimes):
            vision_used = True
            content: list[dict] = [{"type": "text", "text": (user_text or "看看这个") + link_notes}]
            for a in attachments:
                if a["mime"].startswith("image/"):
                    url = await self.gw.image_data_url(a["path"], a["mime"])
                    content.append({"type": "image_url",
                                    "image_url": {"url": url}})
            msgs.append({"role": "user", "content": content})
            # 空=直接用这个会话的模型(原生多模态)
            model = "" if cross_provider else (self.cfg.llm.vision_model or "")
        else:
            extra = link_notes
            if attachments:
                names = ", ".join(a["name"] for a in attachments)
                extra += f"\n(用户发送了附件: {names})"
            msgs.append({"role": "user", "content": user_text + extra})
            model = ""

        # AgentLoop: 工具循环 + 流式透传; 异常向上抛, 由 finally 兜底落库
        full_content = ""
        round_text = ""  # 当前轮已流出文本, 异常/中断时用于兜底落库
        used_tools = False
        tools_used: list[dict] = []   # 逐个记下来, 前端刷新后还能显示"Echo 做了什么"
        persisted = False
        try:
            async for ev in self.loop.run(msgs, model=model or None, message_id=user_mid,
                                          provider=provider or None,
                                          thinking=thinking or None):
                if ev["type"] == "delta":
                    round_text += ev["text"]
                    yield ev
                elif ev["type"] == "tool":
                    tools_used.append({"name": ev.get("name") or "",
                                       "ok": (ev.get("result") or {}).get("ok") is not False})
                    yield ev
                elif ev["type"] == "final":
                    full_content = ev["content"]
                    used_tools = ev["used_tools"]
                    round_text = ""  # 已并入 final, 防兜底落库时重复计入

            # 情绪标签剥离(中间轮次残留的也一并清掉)
            full_content, emotion = strip_emotion(full_content)

            # 持久化 assistant 消息; 同秒内完成时 +1s 保证 user→assistant 排序稳定
            aid = new_id()
            wrote = await self._persist_reply(session_id, aid, full_content, emotion,
                                              used_tools, user_ts, tools=tools_used)
            persisted = True

            yield {"type": "emotion", "emotion": emotion}
            # 把落库时算好的 ms 一起回给正在看直播的前端, 否则"当场看到的"和"刷新后看到的"会不一致
            yield {"type": "done", "message_id": aid, "content": full_content,
                   "ms": wrote.get("ms", 0)}

            # 后台记忆抽取(失败不影响对话)
            if self.cfg.memory.auto_extract:
                recent = [{"role": x["role"], "content": x["content"]}
                          for x in msgs if x.get("role") in ("user", "assistant")
                          and isinstance(x.get("content"), str)][-6:]
                if vision_used and user_text:
                    recent.append({"role": "user", "content": user_text})
                if full_content:
                    recent.append({"role": "assistant", "content": full_content})
                # 本轮 user/assistant 消息 id 随行, 记忆落库时回链来源(T30 审计)
                for item in reversed(recent):
                    if item["role"] == "user":
                        item["id"] = user_mid
                        break
                if recent and recent[-1]["role"] == "assistant":
                    recent[-1]["id"] = aid
                self._spawn_bg(self.memory.extract_from_conversation(recent))
            # 后台滚动压缩: 长会话把窗口外旧消息并入摘要
            self._spawn_bg(maybe_compact(self.cfg, self.gw, self.sm, session_id))
        finally:
            # 客户端中断/LLM 异常: 已流出的部分回复也落库, 不丢内容。
            # 这里绝对不能 await: 按「停止」是整条请求被取消(anyio cancel scope),
            # 兜底写库自己也会立刻收到 CancelledError, 而 except Exception 接不住它
            # —— 实测结果就是半截话根本没进库, 中断标记也就永远不可能出现。
            # 改成派一个脱离当前取消域的任务, 和后台记忆抽取/滚动压缩走同一条路。
            if not persisted:
                partial = full_content
                if full_content and round_text:
                    partial = full_content + "\n" + round_text
                elif round_text:
                    partial = round_text
                clean, emo = strip_emotion(partial)
                if clean.strip():
                    self._spawn_bg(self._persist_reply(
                        session_id, new_id(), clean, emo, used_tools, user_ts,
                        interrupted=True, tools=tools_used))

    async def _persist_reply(self, session_id: str, mid: str, content: str,
                             emotion: str, used_tools: bool,
                             user_ts: dt.datetime, interrupted: bool = False,
                             tools: list[dict] | None = None) -> dict:
        ts = now()
        # 耗时直接由"用户消息落库"和"回复落库"两个时间戳差出来(含链接摄取与工具执行),
        # 不必再引一个计时器。必须在下面这个 +1s 修正之前算, 否则秒回会被记成整整 1 秒。
        ms = round((ts - user_ts).total_seconds() * 1000)
        if ts <= user_ts:
            ts = user_ts + dt.timedelta(seconds=1)
        meta = {"had_tools": used_tools,
                **({"tools": tools} if tools else {}),
                **({"ms": ms} if ms > 0 else {}),
                **({"interrupted": True} if interrupted else {})}
        async with self.sm() as s, s.begin():
            s.add(Message(id=mid, session_id=session_id, role="assistant",
                          content=content, emotion=emotion, created_at=ts, meta=meta))
            sess = await s.get(Session_, session_id)
            if sess:
                sess.updated_at = now()
        return meta

    # ---- 滚动摘要(委托 agent.compaction) ------------------------------
    async def maybe_compact(self, session_id: str) -> None:
        await maybe_compact(self.cfg, self.gw, self.sm, session_id)
