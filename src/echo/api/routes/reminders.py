"""提醒路由(T48): 「Echo 提醒」账本的可见入口.

主动消息(待办到期 / 日程 / 意图复活 / 定时触发器)一直都落库, 但 T43 把这个会话从
会话列表里拿掉之后, 界面上再没有地方看得到它们 —— 用户测了一次"一分钟后提醒我",
提醒确实到了, 却既没弹出来也找不到记录。这里把账本按时间倒序列出来, 并带上关联的
待办/日程, 供右侧面板的「提醒」页签直接处理。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import literal_column, select

from ...db import Event, Message, Task
from ..deps import get_state
from ..state import AppState

router = APIRouter()


@router.get("/reminders")
async def list_reminders(limit: int = Query(default=40, ge=1, le=200),
                         st: AppState = Depends(get_state)):
    """只返回带 trigger 标记的主动消息; 手机分享也落在这本账里, 不在此列.

    同一秒内的多条按写入顺序排(rowid): id 是随机的, 拿它决胜会让连着到的两条顺序随机。
    """
    from ...services.triggers import ensure_inbox

    inbox = await ensure_inbox(st.sm)
    async with st.sm() as s:
        # 多取一倍: 账本里混着非提醒的消息, 过滤后才够数
        rows = list((await s.execute(
            select(Message).where(Message.session_id == inbox.id)
            .order_by(Message.created_at.desc(), literal_column("messages.rowid").desc())
            .limit(limit * 2))).scalars().all())
        picked, task_ids, event_ids = [], set(), set()
        for m in rows:
            meta = m.meta if isinstance(m.meta, dict) else None
            if not meta or not meta.get("trigger"):
                continue
            picked.append((m, meta))
            task_ids.update(meta.get("task_ids") or [])
            event_ids.update(meta.get("event_ids") or [])
            if len(picked) >= limit:
                break
        tasks = {t.id: t for t in (await s.execute(
            select(Task).where(Task.id.in_(task_ids)))).scalars().all()} if task_ids else {}
        events = {e.id: e for e in (await s.execute(
            select(Event).where(Event.id.in_(event_ids)))).scalars().all()} if event_ids else {}
    return [{
        "id": m.id, "content": m.content, "created_at": m.created_at.isoformat(),
        "trigger": meta["trigger"], "level": meta.get("level", ""), "reason": meta.get("reason", ""),
        "memory_id": meta.get("memory_id"),
        "tasks": [{"id": t.id, "title": t.title, "status": t.status,
                   "due_at": t.due_at.isoformat() if t.due_at else None}
                  for t in (tasks.get(i) for i in meta.get("task_ids") or []) if t],
        "events": [{"id": e.id, "title": e.title, "at": e.at.isoformat() if e.at else None}
                   for e in (events.get(i) for i in meta.get("event_ids") or []) if e],
    } for m, meta in picked]
