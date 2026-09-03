"""对话编排: 上下文组装 + 工具调用循环 + SSE 事件流 + 后台记忆抽取."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import re

from sqlalchemy import select

from .config import Config
from .db import Message, Session_, Task, new_id, now
from .ingest import ingest_urls
from .llm import LLMGateway
from .memory import MemoryEngine

log = logging.getLogger("echo.chat")

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
EMOTIONS = {"happy", "calm", "excited", "concerned", "playful", "proud", "neutral"}
_EMOTION_ANY_RE = re.compile(r"\[\[emotion:([a-zA-Z_]+)\]\]")
MAX_TOOL_ROUNDS = 4


def strip_emotion(text: str) -> tuple[str, str]:
    """剥离全部情绪标签(工具循环中间轮次也可能带), 返回 (干净文本, 情绪)."""
    emotion = "neutral"
    for m in _EMOTION_ANY_RE.finditer(text):
        if m.group(1).lower() in EMOTIONS:
            emotion = m.group(1).lower()
    return _EMOTION_ANY_RE.sub("", text).rstrip(), emotion

EMOTION_RULE = (
    "【输出协议】每次回复的最后一行必须是情绪标签行，格式: [[emotion:标签]]，"
    "标签只能从 happy, calm, excited, concerned, playful, proud, neutral 中选一个。"
)

TOOL_DEFS = [
    {"type": "function", "function": {
        "name": "create_task",
        "description": "为用户创建一条待办。当用户提到要做的事、计划、截止日期或提醒时调用。"
                       "示例: 用户说'周五之前把报告发给老板' → create_task(title='把报告发给老板', due_at='本周五的日期')",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "待办标题, 一句话, 以动作为主体"},
                "notes": {"type": "string", "description": "补充说明, 可空"},
                "due_at": {"type": "string",
                           "description": "截止时间, 格式 YYYY-MM-DD 或 YYYY-MM-DD HH:MM, 无明确时间则留空"},
            },
            "required": ["title"],
        },
    }},
    {"type": "function", "function": {
        "name": "list_tasks",
        "description": "查看用户的待办列表。当用户询问今天/本周要做什么、有哪些事没做完时调用。",
        "parameters": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["open", "done"],
                           "description": "open=未完成(默认) done=已完成"},
            },
        },
    }},
    {"type": "function", "function": {
        "name": "update_task",
        "description": "更新待办: 完成/放弃/延后/改时间。当用户说'这件事搞定了''那个往后推推'时调用。",
        "parameters": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "待办 id (list_tasks 返回的)"},
                "status": {"type": "string", "enum": ["done", "dropped", "open"]},
                "due_at": {"type": "string", "description": "新截止时间, 同 create_task 格式"},
                "snooze_days": {"type": "number", "description": "延后天数"},
            },
            "required": ["id"],
        },
    }},
    {"type": "function", "function": {
        "name": "remember",
        "description": "把关于用户的重要信息存入长期记忆。当用户明确说'记住这个'，或你判断某信息"
                       "长期有价值且值得立即确保记住时调用。日常对话无需每次调用——系统会自动抽取，"
                       "只在重要或用户要求时用。",
        "parameters": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "一句话, 以用户为主体, 如'用户的女儿小名叫糖糖'"},
                "kind": {"type": "string", "enum": ["fact", "profile", "episode"],
                         "description": "profile=稳定偏好特质, fact=事实/计划, episode=素材碎片"},
                "importance": {"type": "integer", "description": "1-10, 核心信息7-10, 一般4-6, 琐事1-3"},
            },
            "required": ["content"],
        },
    }},
    {"type": "function", "function": {
        "name": "recall",
        "description": "主动检索长期记忆。当你需要回忆与当前话题相关的用户往事/偏好/细节，而系统注入的"
                       "记忆不够用时调用。示例: 用户问'我上次说的那个民宿叫什么来着' → recall(query='民宿')",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索词, 用话题关键词"},
                "limit": {"type": "integer", "description": "返回条数, 默认5"},
            },
            "required": ["query"],
        },
    }},
    {"type": "function", "function": {
        "name": "forget",
        "description": "删除一条已失效或错误的记忆。当用户纠正'我早就不在那家公司了'时调用，"
                       "系统会按描述定位最匹配的一条删除。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "要忘记的内容描述"},
            },
            "required": ["query"],
        },
    }},
]


def parse_due(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            d = dt.datetime.strptime(s, fmt)
            if fmt == "%Y-%m-%d":
                d = d.replace(hour=9)
            return d
        except ValueError:
            continue
    return None


class ChatService:
    def __init__(self, cfg: Config, gateway: LLMGateway, memory: MemoryEngine, sessionmaker):
        self.cfg = cfg
        self.gw = gateway
        self.memory = memory
        self.sm = sessionmaker
        self._bg: set[asyncio.Task] = set()  # 持引用防后台抽取任务被 GC

    # ---- 上下文 -------------------------------------------------------
    async def _task_summary(self) -> str:
        async with self.sm() as s:
            tasks = list((await s.execute(
                select(Task).where(Task.status == "open")
                .order_by(Task.due_at.is_(None), Task.due_at, Task.created_at)
            )).scalars().all())
        if not tasks:
            return ""
        t0 = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        lines = []
        for t in tasks[:20]:
            if t.snoozed_until and t.snoozed_until > now():
                tag = f"(延后至{t.snoozed_until:%m-%d})"
            elif t.due_at is None:
                tag = "(无时间)"
            elif t.due_at < t0:
                tag = f"(已过期 {t.due_at:%m-%d})"
            else:
                tag = f"({t.due_at:%m-%d %H:%M})" if t.due_at.time() else f"({t.due_at:%m-%d})"
            lines.append(f"- [{t.id[:8]}] {t.title} {tag}")
        return "【用户当前待办】\n" + "\n".join(lines)

    async def build_system(self, session_id: str, user_text: str) -> str:
        n = dt.datetime.now()
        parts = [
            self.cfg.persona.style,
            EMOTION_RULE,
            f"【现在时间】{n:%Y-%m-%d} {WEEKDAYS[n.weekday()]} {n:%H:%M}",
        ]
        # 会话早期内容的滚动摘要(上下文压缩, Anthropic compaction 模式)
        async with self.sm() as s:
            sess = await s.get(Session_, session_id)
            if sess and sess.summary:
                parts.append(f"【本会话早期内容摘要】\n{sess.summary}")
        profiles = await self.memory.profiles()
        if profiles:
            parts.append("【关于用户的长期画像】\n" + "\n".join(f"- {m.content}" for m in profiles))
        hits = await self.memory.search(user_text, k=self.cfg.memory.retrieval_k)
        if hits:
            seen = {m.id for m in profiles}
            rel = [m for m, _ in hits if m.id not in seen]
            if rel:
                parts.append("【与本次对话相关的记忆】\n" + "\n".join(f"- {m.content}" for m in rel))
        ts = await self._task_summary()
        if ts:
            parts.append(ts)
        parts.append("需要增删改待办时, 使用提供的工具而不是只口头描述。")
        return "\n\n".join(parts)

    async def _history(self, session_id: str) -> list[Message]:
        async with self.sm() as s:
            rows = (await s.execute(
                select(Message).where(Message.session_id == session_id)
                .order_by(Message.created_at.desc(), Message.id.desc())
                .limit(self.cfg.llm.max_history)
            )).scalars().all()
        return list(reversed(rows))

    @staticmethod
    def _history_item(m: Message) -> dict | None:
        content = m.content
        if m.role == "assistant" and m.meta and m.meta.get("had_tools"):
            content = content or "(操作了待办)"
        if not content:
            return None
        return {"role": "user" if m.role in ("user", "system") else "assistant", "content": content}

    # ---- 工具执行 -----------------------------------------------------
    async def execute_tool(self, name: str, args: dict, message_id: str | None = None) -> dict:
        # 记忆类工具由引擎自管会话
        if name == "remember":
            kind = args.get("kind") if args.get("kind") in ("fact", "profile", "episode") else "fact"
            try:
                importance = int(args.get("importance", 5))
            except (TypeError, ValueError):
                importance = 5
            return await self.memory.agent_remember(
                str(args.get("content", "")).strip(), kind, importance)
        if name == "recall":
            return await self.memory.agent_recall(
                str(args.get("query", "")), int(args.get("limit", 5) or 5))
        if name == "forget":
            return await self.memory.agent_forget(str(args.get("query", "")))

        async with self.sm() as s, s.begin():
            if name == "create_task":
                due = parse_due(args.get("due_at"))
                t = Task(title=str(args.get("title", ""))[:250] or "(无标题)",
                         notes=str(args.get("notes") or ""),
                         due_at=due, created_from_message_id=message_id)
                s.add(t)
                await s.flush()
                return {"ok": True, "id": t.id, "title": t.title,
                        "due_at": f"{t.due_at:%Y-%m-%d %H:%M}" if t.due_at else None}
            if name == "list_tasks":
                status = args.get("status", "open")
                rows = (await s.execute(
                    select(Task).where(Task.status == status)
                    .order_by(Task.due_at.is_(None), Task.due_at)
                    .limit(50))).scalars().all()
                return {"ok": True, "tasks": [
                    {"id": t.id[:8], "title": t.title,
                     "due_at": f"{t.due_at:%Y-%m-%d %H:%M}" if t.due_at else None}
                    for t in rows]}
            if name == "update_task":
                tid = str(args.get("id", ""))
                t = None
                if tid:
                    t = (await s.execute(select(Task).where(
                        Task.id == tid))).scalar_one_or_none()
                if t is None and tid:
                    t = (await s.execute(select(Task).where(
                        Task.id.like(f"{tid}%")))).scalars().first()
                if t is None:
                    return {"ok": False, "error": f"待办不存在: {tid}"}
                if args.get("status"):
                    t.status = str(args["status"])
                    t.completed_at = now() if t.status == "done" else None
                if args.get("due_at"):
                    t.due_at = parse_due(args["due_at"])
                if args.get("snooze_days") is not None:
                    t.snoozed_until = now() + dt.timedelta(days=float(args["snooze_days"]))
                await s.flush()
                return {"ok": True, "id": t.id, "title": t.title, "status": t.status}
        return {"ok": False, "error": f"未知工具 {name}"}

    # ---- 主流程 -------------------------------------------------------
    async def stream_chat(self, session_id: str, user_text: str,
                          attachments: list[dict] | None = None):
        """产出 SSE 事件 dict. 附件元素: {id,name,mime,path}.
        用户/助手消息的持久化都在本方法内完成."""
        yield {"type": "session", "session_id": session_id}

        # 先取历史再落本条用户消息, 保证本条不重复进入上下文
        history = await self._history(session_id)
        att_meta = [{"id": a["id"], "mime": a["mime"]} for a in (attachments or [])] or None
        async with self.sm() as s, s.begin():
            user_msg = Message(session_id=session_id, role="user",
                               content=user_text, attachments=att_meta)
            s.add(user_msg)
            await s.flush()
            user_ts = user_msg.created_at

        # 链接摄取: 抓正文+低档摘要, 注入上下文并存为情景记忆
        link_notes = ""
        if user_text and "http" in user_text.lower():
            yield {"type": "status", "text": "正在读取链接…"}
            try:
                links = await ingest_urls(self.gw, user_text)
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

        msgs: list[dict] = [{"role": "system", "content": await self.build_system(session_id, user_text)}]
        for m in history:
            item = self._history_item(m)
            if item:
                msgs.append(item)

        mimes = [a["mime"] for a in (attachments or [])]
        vision_used = False
        if attachments and self.gw.vision_ok(mimes):
            vision_used = True
            content: list[dict] = [{"type": "text", "text": (user_text or "看看这个") + link_notes}]
            for a in attachments:
                if a["mime"].startswith("image/"):
                    content.append({"type": "image_url",
                                    "image_url": {"url": self.gw.image_data_url(a["path"], a["mime"])}})
            msgs.append({"role": "user", "content": content})
            model = self.cfg.llm.vision_model
        else:
            extra = link_notes
            if attachments:
                names = ", ".join(a["name"] for a in attachments)
                extra += f"\n(用户发送了附件: {names})"
            msgs.append({"role": "user", "content": user_text + extra})
            model = None

        # 工具循环 + 流式; 多轮文本累积, 避免中间轮次内容被末轮覆盖
        full_content = ""
        round_text = ""  # 当前轮已流出文本, 异常/中断时用于兜底落库
        used_tools = False
        persisted = False
        try:
            for _round in range(MAX_TOOL_ROUNDS):
                round_text = ""
                end_ev = None
                async for ev in self.gw.astream(msgs, tools=TOOL_DEFS, model=model):
                    if ev["type"] == "delta":
                        round_text += ev["text"]
                        yield ev
                    elif ev["type"] == "end":
                        end_ev = ev
                if end_ev is None:
                    # 流中途失败/取消: 保留本轮已流出的部分文本
                    if full_content and round_text:
                        full_content += "\n" + round_text
                    else:
                        full_content += round_text
                    break
                text = end_ev["content"] or round_text
                if full_content and text:
                    full_content += "\n" + text
                else:
                    full_content += text
                round_text = ""  # 本轮文本已并入 full_content, 防异常兜底时重复
                calls = end_ev["tool_calls"]
                if not calls:
                    break
                used_tools = True
                msgs.append({"role": "assistant", "content": end_ev["content"] or None, "tool_calls": [
                    {"id": c["id"], "type": "function",
                     "function": {"name": c["name"], "arguments": c["args"]}}
                    for c in calls]})
                for c in calls:
                    try:
                        args = json.loads(c["args"]) if c["args"].strip() else {}
                    except json.JSONDecodeError:
                        args, result = {}, {"ok": False, "error": "参数解析失败"}
                    else:
                        result = await self.execute_tool(c["name"], args)
                    yield {"type": "tool", "name": c["name"], "result": result}
                    msgs.append({"role": "tool", "tool_call_id": c["id"],
                                 "content": json.dumps(result, ensure_ascii=False)})
                model = None  # 后续轮次用主模型

            # 情绪标签剥离(中间轮次残留的也一并清掉)
            full_content, emotion = strip_emotion(full_content)

            # 持久化 assistant 消息; 同秒内完成时 +1s 保证 user→assistant 排序稳定
            aid = new_id()
            await self._persist_reply(session_id, aid, full_content, emotion,
                                      used_tools, user_ts)
            persisted = True

            yield {"type": "emotion", "emotion": emotion}
            yield {"type": "done", "message_id": aid, "content": full_content}

            # 后台记忆抽取(失败不影响对话)
            if self.cfg.memory.auto_extract:
                recent = [{"role": x["role"], "content": x["content"]}
                          for x in msgs if x.get("role") in ("user", "assistant")
                          and isinstance(x.get("content"), str)][-6:]
                if vision_used and user_text:
                    recent.append({"role": "user", "content": user_text})
                if full_content:
                    recent.append({"role": "assistant", "content": full_content})
                task = asyncio.create_task(self.memory.extract_from_conversation(recent))
                self._bg.add(task)
                task.add_done_callback(self._bg.discard)
            # 后台滚动压缩: 长会话把窗口外旧消息并入摘要
            task2 = asyncio.create_task(self.maybe_compact(session_id))
            self._bg.add(task2)
            task2.add_done_callback(self._bg.discard)
        finally:
            # 客户端中断/LLM 异常: 已流出的部分回复也落库, 不丢内容
            if not persisted:
                partial = full_content
                if full_content and round_text:
                    partial = full_content + "\n" + round_text
                elif round_text:
                    partial = round_text
                clean, emo = strip_emotion(partial)
                if clean.strip():
                    try:
                        await self._persist_reply(session_id, new_id(), clean, emo,
                                                  used_tools, user_ts, interrupted=True)
                    except Exception:  # noqa: BLE001
                        log.warning("中断回复兜底落库失败")

    async def _persist_reply(self, session_id: str, mid: str, content: str,
                             emotion: str, used_tools: bool,
                             user_ts: dt.datetime, interrupted: bool = False) -> None:
        ts = now()
        if ts <= user_ts:
            ts = user_ts + dt.timedelta(seconds=1)
        async with self.sm() as s, s.begin():
            s.add(Message(id=mid, session_id=session_id, role="assistant",
                          content=content, emotion=emotion, created_at=ts,
                          meta={"had_tools": used_tools, **({"interrupted": True} if interrupted else {})}))
            sess = await s.get(Session_, session_id)
            if sess:
                sess.updated_at = now()

    # ---- 滚动摘要(上下文压缩) ----------------------------------------
    async def maybe_compact(self, session_id: str) -> None:
        """会话消息数超过阈值时, 把检索窗口(max_history)之外的旧消息连同旧摘要压缩成新摘要.
        摘要注入 system prompt, 保证长对话不丢失早期关键信息也不撑爆上下文."""
        threshold = self.cfg.memory.summarize_after
        try:
            async with self.sm() as s:
                sess = await s.get(Session_, session_id)
                if sess is None:
                    return
                count = len((await s.execute(
                    select(Message.id).where(Message.session_id == session_id)
                )).all())
                if count < threshold:
                    return
                old_summary = sess.summary or ""
                # 窗口外的旧消息(较旧的一半, 最多 40 条)
                rows = (await s.execute(
                    select(Message).where(Message.session_id == session_id)
                    .order_by(Message.created_at.asc(), Message.id.asc())
                    .limit(max(count - self.cfg.llm.max_history, 0))
                )).scalars().all()
            old_msgs = [m for m in rows if m.role in ("user", "assistant")][:40]
            if not old_msgs and not old_summary:
                return
            transcript = old_summary and (f"已有摘要:\n{old_summary}\n\n") or ""
            transcript += "\n".join(
                f"{'用户' if m.role == 'user' else 'Echo'}: {m.content[:200]}" for m in old_msgs)
            summary = await self.gw.complete(
                [{"role": "system",
                  "content": "把这段对话早期内容压缩成不超过300字的摘要, 保留: 关键决定、"
                             "重要事实、待办相关约定、双方的重要观点。直接输出摘要正文。"},
                 {"role": "user", "content": transcript}],
                temperature=0.2)
            summary = (summary or "").strip()
            if summary:
                async with self.sm() as s, s.begin():
                    sess = await s.get(Session_, session_id)
                    if sess:
                        sess.summary = summary
        except Exception as e:  # noqa: BLE001
            log.warning("会话压缩失败(不影响对话): %s", e)
