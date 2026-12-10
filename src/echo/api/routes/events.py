"""事件路由: 时间事实(生日/例会/汇报)的 CRUD(T35).

与待办分轨: 事件没有"完成/延后", 只有"下一次什么时候"(周期事件自动推进)。
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ...db import Event
from ...services.events import EventService, roll_recurring
from ...services.tasks import parse_due
from ..deps import get_state
from ..state import AppState

router = APIRouter()


class EventBody(BaseModel):
    title: str = Field(min_length=1, max_length=250)
    at: str = Field(max_length=32)  # YYYY-MM-DD 或 YYYY-MM-DD HH:MM
    recur: Literal["", "weekly", "monthly", "yearly"] = ""
    notes: str = Field(default="", max_length=2000)


class EventPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=250)
    at: str | None = Field(default=None, max_length=32)
    recur: Literal["", "weekly", "monthly", "yearly"] | None = None
    notes: str | None = Field(default=None, max_length=2000)


def event_dict(e: Event) -> dict:
    return {"id": e.id, "title": e.title, "notes": e.notes,
            "at": e.at.isoformat() if e.at else None,
            "recur": e.recur or "",
            "created_at": e.created_at.isoformat()}


@router.get("/events")
async def list_events(include_past: bool = False, limit: int = 50,
                      st: AppState = Depends(get_state)):
    # 负数 LIMIT 在 SQLite 里等于不限量: 与 memories 路由同规钳住
    limit = min(max(limit, 1), 200)
    await roll_recurring(st.sm)  # 读时兜底滚动, 保证调度器没跑(测试/刚启动)时列表也向前看
    rows = await EventService(st.sm).list(include_past=include_past, limit=limit)
    return [event_dict(e) for e in rows]


@router.post("/events")
async def create_event(body: EventBody, st: AppState = Depends(get_state)):
    at = parse_due(body.at)
    if at is None:
        raise HTTPException(422, "时间格式: YYYY-MM-DD 或 YYYY-MM-DD HH:MM")
    e = await EventService(st.sm).create(body.title, at, recur=body.recur, notes=body.notes)
    return event_dict(e)


@router.patch("/events/{eid}")
async def update_event(eid: str, body: EventPatch, st: AppState = Depends(get_state)):
    at = parse_due(body.at) if body.at is not None else None
    if body.at is not None and at is None:
        raise HTTPException(422, "时间格式: YYYY-MM-DD 或 YYYY-MM-DD HH:MM")
    e = await EventService(st.sm).update(
        eid, title=body.title, at=at, recur=body.recur, notes=body.notes)
    if e is None:
        raise HTTPException(404)
    return event_dict(e)


@router.delete("/events/{eid}")
async def delete_event(eid: str, st: AppState = Depends(get_state)):
    if not await EventService(st.sm).delete(eid):
        raise HTTPException(404)
    return {"ok": True}
