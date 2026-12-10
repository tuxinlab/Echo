"""任务路由: 待办 CRUD(T12: 请求体改 Pydantic 模型, 非法字段返回 422 而非 500)."""
from __future__ import annotations

import datetime as dt
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from ...db import Task, now
from ...services.tasks import TaskService, is_postponed, parse_due, resolve_snooze_preset
from ..deps import get_state
from ..state import AppState

router = APIRouter()


class TaskBody(BaseModel):
    title: str = Field(min_length=1, max_length=250)
    notes: str = Field(default="", max_length=2000)
    due_at: str | None = Field(default=None, max_length=32)


class TaskPatch(BaseModel):
    status: Literal["open", "done", "dropped"] | None = None
    due_at: str | None = Field(default=None, max_length=32)
    snooze_days: float | None = Field(default=None, ge=0, le=365, allow_inf_nan=False)
    snooze_preset: Literal["tomorrow", "3d", "weekend", "next_monday"] | None = None


def task_dict(t: Task) -> dict:
    return {"id": t.id, "title": t.title, "notes": t.notes, "status": t.status,
            "due_at": t.due_at.isoformat() if t.due_at else None,
            "snoozed_until": t.snoozed_until.isoformat() if t.snoozed_until else None,
            "snooze_count": t.snooze_count or 0, "priority": t.priority,
            "created_at": t.created_at.isoformat()}


@router.get("/tasks")
async def list_tasks(status: str = "open", view: str = "all",
                     st: AppState = Depends(get_state)):
    """view=day(今日+逾期+无日期) | week(未来7天含逾期+无日期) | all(T1 日/周视图).

    无日期待办必须进 day/week: 聊天工具/投递箱转的待办多半没有 due_at,
    排除它们会让任务在默认视图(day)里"消失"。
    """
    t0 = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    async with st.sm() as s:
        q = select(Task).order_by(
            Task.due_at.is_(None), Task.priority, Task.due_at, Task.created_at).limit(200)
        if status != "all":
            q = q.where(Task.status == status)
        if view == "day":
            q = q.where(or_(Task.due_at.is_(None),
                            Task.due_at < t0 + dt.timedelta(days=1)))
        elif view == "week":
            q = q.where(or_(Task.due_at.is_(None),
                            Task.due_at < t0 + dt.timedelta(days=7)))
        rows = (await s.execute(q)).scalars().all()
    return [task_dict(t) for t in rows]


@router.post("/tasks")
async def create_task(body: TaskBody, st: AppState = Depends(get_state)):
    due = parse_due(body.due_at)
    if body.due_at and due is None:  # 显式给了但解析不了 → 422, 不许静默建"无日期"任务
        raise HTTPException(422, f"无法解析的到期时间: {body.due_at!r} (格式: YYYY-MM-DD [HH:MM])")
    svc = TaskService(st.sm)
    t = await svc.create(body.title, notes=body.notes, due_at=due)
    return task_dict(t)


@router.patch("/tasks/{tid}")
async def update_task(tid: str, body: TaskPatch, st: AppState = Depends(get_state)):
    async with st.sm() as s, s.begin():
        t = await s.get(Task, tid)
        if t is None:
            raise HTTPException(404)
        if "due_at" in body.model_fields_set:
            # 显式传入但解析不了 → 422; null/空串才是"清除", 缺省 = 不动
            if body.due_at and parse_due(body.due_at) is None:
                raise HTTPException(422, f"无法解析的到期时间: {body.due_at!r}")
            new_due = parse_due(body.due_at)
        else:
            new_due = ...
        if new_due is ... and body.snooze_preset:
            new_due = resolve_snooze_preset(body.snooze_preset)
        explicit = body.snooze_days is not None or body.snooze_preset is not None
        if explicit or (new_due is not ... and is_postponed(t.due_at, new_due)):
            t.snooze_count = (t.snooze_count or 0) + 1  # 连延计数(显式延后必计, 往后改期也计)
        if body.status is not None:
            t.status = body.status
            t.completed_at = now() if t.status == "done" else None
        if new_due is not ...:
            t.due_at = new_due
        if body.snooze_days is not None:
            t.snoozed_until = now() + dt.timedelta(days=float(body.snooze_days))
        return task_dict(t)
