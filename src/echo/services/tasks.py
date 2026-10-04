"""任务领域服务: 待办的增删改查 + 时间解析.

智能体工具(agent/tools.py)与 HTTP 路由(api/routes)共用同一实现, 消除重复。
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select

from ..db import Task, now


def parse_due(s: str | None) -> dt.datetime | None:
    """解析 LLM/用户给的时间: YYYY-MM-DD HH:MM | YYYY-MM-DDTHH:MM[:SS] | YYYY-MM-DD(默认09:00)."""
    if not s:
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            d = dt.datetime.strptime(s, fmt)
            if fmt == "%Y-%m-%d":
                d = d.replace(hour=9)
            return d
        except ValueError:
            continue
    return None


SNOOZE_PRESETS = ("tomorrow", "3d", "weekend", "next_monday")


def resolve_snooze_preset(preset: str) -> dt.datetime:
    """延后预设(T3): 明天/3天/周末/下周一 → 具体时刻(默认上午 9 点)."""
    n = dt.datetime.now()
    base = (n + dt.timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    if preset == "tomorrow":
        return base
    if preset == "3d":
        return base + dt.timedelta(days=2)
    if preset == "weekend":
        days = (5 - n.weekday()) % 7 or 7  # 周一=0 ... 周六=5; 周六当天视作"下周末"
        return (n + dt.timedelta(days=days)).replace(hour=9, minute=0, second=0, microsecond=0)
    if preset == "next_monday":
        days = (7 - n.weekday()) % 7 or 7  # 周一当天 = 下周一
        return (n + dt.timedelta(days=days)).replace(hour=9, minute=0, second=0, microsecond=0)
    raise ValueError(f"未知延后预设: {preset}")


def is_postponed(prev_due: dt.datetime | None, new_due: dt.datetime | None) -> bool:
    """延后判定(T27 连延点名): 把到期时间往后推算一次延后.

    首次给无期任务设到期不算, 提前(收紧)不算; 显式延后操作(snooze/预设)由调用方
    以 explicit 标志直接计, 不走本函数。
    """
    return bool(prev_due and new_due and new_due > prev_due)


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
                # 前缀来自模型/MCP 调用方, 不受信: 转义 LIKE 通配符, 防 "%" 命中任意行
                esc = tid.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                t = (await s.execute(select(Task).where(
                    Task.id.like(f"{esc}%", escape="\\")))).scalars().first()
            return t

    async def update(self, tid: str, *, status: str | None = None,
                     due_at: dt.datetime | None = None,
                     snooze_days: float | None = None,
                     priority: int | None = None,
                     explicit_postpone: bool = False) -> Task | None:
        """只更新显式传入的字段(None = 不变). explicit_postpone: 预设延后等显式操作必计一次."""
        t = await self.get(tid)
        if t is None:
            return None
        postponed = (explicit_postpone or snooze_days is not None
                     or is_postponed(t.due_at, due_at))
        async with self.sm() as s, s.begin():
            t = await s.get(Task, t.id)
            if status:
                t.status = str(status)
                t.completed_at = now() if t.status == "done" else None
            if due_at is not None:
                t.due_at = due_at
            if snooze_days is not None:
                # 数值来自模型时不受信: 非法/溢出值直接抛错(工具层兜底转为错误回执)
                days = float(snooze_days)
                if not 0 <= days <= 365:
                    raise ValueError(f"snooze_days 超出范围(0~365): {days}")
                t.snoozed_until = now() + dt.timedelta(days=days)
            if priority is not None:
                t.priority = max(1, min(3, int(priority)))
            if postponed:
                t.snooze_count = (t.snooze_count or 0) + 1
            await s.flush()
            return t
