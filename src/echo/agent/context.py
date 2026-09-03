"""上下文组装: system prompt 与对话历史的构建.

每次对话的 system = 人设 + 情绪协议 + 时间 + 会话摘要 + 用户画像 + 相关记忆 + 待办摘要。
历史窗口取最近 max_history 条; 更早内容靠滚动摘要(compaction)补入。
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select

from ..db import Message, Session_, Task, now
from ..services.tasks import TaskService
from .emotion import EMOTION_RULE

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


class ContextBuilder:
    def __init__(self, cfg, memory, sessionmaker):
        self.cfg = cfg
        self.memory = memory
        self.sm = sessionmaker
        self.tasks = TaskService(sessionmaker)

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

    async def history(self, session_id: str) -> list[Message]:
        async with self.sm() as s:
            rows = (await s.execute(
                select(Message).where(Message.session_id == session_id)
                .order_by(Message.created_at.desc(), Message.id.desc())
                .limit(self.cfg.llm.max_history)
            )).scalars().all()
        return list(reversed(rows))

    @staticmethod
    def history_item(m: Message) -> dict | None:
        content = m.content
        if m.role == "assistant" and m.meta and m.meta.get("had_tools"):
            content = content or "(操作了待办)"
        if not content:
            return None
        return {"role": "user" if m.role in ("user", "system") else "assistant", "content": content}
