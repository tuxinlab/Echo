"""任务领域服务: 待办的增删改查 + 时间解析.

智能体工具(agent/tools.py)与 HTTP 路由(api/routes)共用同一实现, 消除重复。
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select

from ..db import Task, now


def parse_due(s: str | None) -> dt.datetime | None:
    """解析 LLM/用户给的时间: YYYY-MM-DD HH:MM | YYYY-MM-DDTHH:MM | YYYY-MM-DD(默认09:00)."""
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


class TaskService:
    def __init__(self, sessionmaker):
        self.sm = sessionmaker

    async def list(self, status: str = "open", limit: int = 50) -> list[Task]:
        async with self.sm() as s:
            return list((await s.execute(
                select(Task).where(Task.status == status)
                .order_by(Task.due_at.is_(None), Task.due_at)
                .limit(limit))).scalars().all())

    async def create(self, title: str, notes: str = "",
                     due_at: dt.datetime | None = None,
                     message_id: str | None = None) -> Task:
        async with self.sm() as s, s.begin():
            t = Task(title=title[:250] or "(无标题)", notes=notes,
                     due_at=due_at, created_from_message_id=message_id)
            s.add(t)
            await s.flush()
            return t

    async def get(self, tid: str) -> Task | None:
        """支持完整 id 或前缀(智能体工具返回的是 8 位短 id)."""
        async with self.sm() as s:
            t = (await s.execute(select(Task).where(Task.id == tid))).scalar_one_or_none()
            if t is None and tid:
                t = (await s.execute(
                    select(Task).where(Task.id.like(f"{tid}%")))).scalars().first()
            return t

    async def update(self, tid: str, *, status: str | None = None,
                     due_at: dt.datetime | None = None,
                     snooze_days: float | None = None) -> Task | None:
        """只更新显式传入的字段(None = 不变)."""
        t = await self.get(tid)
        if t is None:
            return None
        async with self.sm() as s, s.begin():
            t = await s.get(Task, t.id)
            if status:
                t.status = str(status)
                t.completed_at = now() if t.status == "done" else None
            if due_at is not None:
                t.due_at = due_at
            if snooze_days is not None:
                t.snoozed_until = now() + dt.timedelta(days=float(snooze_days))
            await s.flush()
            return t
