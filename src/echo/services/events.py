"""事件领域服务: 时间事实(生日/例会/项目汇报)的增删改查与周期推进.

与 Task 的分工(材料§七 / 七类数据模型): Task="我要做什么", Event="世界什么时候发生什么"。
生日、纪念日这类循环发生的时间事实不是待办——它的"完成"语义是推进到下一次, 而不是勾掉。
"""
from __future__ import annotations

import calendar
import datetime as dt

from sqlalchemy import select

from ..db import Event, now

RECUR_KINDS = ("", "weekly", "monthly", "yearly")


def next_occurrence(at: dt.datetime, recur: str,
                    ref: dt.datetime | None = None) -> dt.datetime:
    """把 at 沿周期向前滚动到第一个晚于 ref(默认当前)的时刻; 无周期原样返回.

    月/年加法保持"日"不变, 溢出贴到月末(1月31日 → 2月28/29日)。
    """
    if recur not in ("weekly", "monthly", "yearly"):
        return at
    n = ref or now()
    cur = at
    for _ in range(5000):  # 防御: 极旧的日期也能滚出来
        if cur > n:
            return cur
        if recur == "weekly":
            cur = cur + dt.timedelta(days=7)
            continue
        months = 1 if recur == "monthly" else 12
        m = cur.month - 1 + months
        y, m = cur.year + m // 12, m % 12 + 1
        d = min(cur.day, calendar.monthrange(y, m)[1])
        cur = cur.replace(year=y, month=m, day=d)
    return cur


async def roll_recurring(sessionmaker) -> int:
    """把**昨天以前**已到期的周期事件推进到下一次(调度循环/列表前调用).

    只滚 at < 今天零点: 今天已过时刻的事件仍保留原 at, 保证"当天扫描"还能点名
    (先滚后扫会把当天漏掉)。单次事件不滚, 过期自然滑出窗口。返回滚动条数。
    """
    t0 = now().replace(hour=0, minute=0, second=0, microsecond=0)
    rolled = 0
    async with sessionmaker() as s, s.begin():
        rows = (await s.execute(
            select(Event).where(Event.recur != "", Event.at < t0))).scalars().all()
        for e in rows:
            e.at = next_occurrence(e.at, e.recur, t0)
            rolled += 1
    return rolled


class EventService:
    def __init__(self, sessionmaker):
        self.sm = sessionmaker

    async def list(self, include_past: bool = False, limit: int = 50) -> list[Event]:
        t0 = now().replace(hour=0, minute=0, second=0, microsecond=0)
        async with self.sm() as s:
            q = select(Event)
            if not include_past:
                q = q.where(Event.at >= t0)  # 今天已过时刻的仍在列(当天还有意义)
            return list((await s.execute(
                q.order_by(Event.at).limit(limit))).scalars().all())

    async def upcoming(self, days: int = 7, limit: int = 5) -> list[Event]:
        """未来 N 天内的事件(含今天), Today/上下文注入用."""
        t0 = now().replace(hour=0, minute=0, second=0, microsecond=0)
        async with self.sm() as s:
            return list((await s.execute(
                select(Event).where(Event.at >= t0,
                                    Event.at < t0 + dt.timedelta(days=max(days, 1)))
                .order_by(Event.at).limit(limit))).scalars().all())

    async def get(self, eid: str) -> Event | None:
        """支持完整 id 或前缀(智能体工具返回 8 位短 id, 与 TaskService 一致)."""
        async with self.sm() as s:
            e = (await s.execute(select(Event).where(Event.id == eid))).scalar_one_or_none()
            if e is None and eid:
                # 前缀来自模型/MCP 调用方, 不受信: 转义 LIKE 通配符(与 TaskService 同规)
                esc = eid.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                e = (await s.execute(select(Event).where(
                    Event.id.like(f"{esc}%", escape="\\")))).scalars().first()
            return e

    async def create(self, title: str, at: dt.datetime, recur: str = "",
                     notes: str = "", message_id: str | None = None) -> Event:
        if recur not in RECUR_KINDS:
            recur = ""
        async with self.sm() as s, s.begin():
            e = Event(title=title[:250] or "(无标题)", at=at, recur=recur, notes=notes,
                      created_from_message_id=message_id)
            s.add(e)
            await s.flush()
            return e

    async def update(self, eid: str, *, title: str | None = None,
                     at: dt.datetime | None = None, recur: str | None = None,
                     notes: str | None = None) -> Event | None:
        e = await self.get(eid)
        if e is None:
            return None
        async with self.sm() as s, s.begin():
            e = await s.get(Event, e.id)
            if title is not None:
                e.title = title[:250] or e.title
            if at is not None:
                e.at = at
            if recur is not None:
                e.recur = recur if recur in RECUR_KINDS else ""
            if notes is not None:
                e.notes = notes
            await s.flush()
            return e

    async def delete(self, eid: str) -> bool:
        e = await self.get(eid)
        if e is None:
            return False
        async with self.sm() as s, s.begin():
            obj = await s.get(Event, e.id)
            await s.delete(obj)
        return True
