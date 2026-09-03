"""任务路由: 待办 CRUD(T12: 请求体改 Pydantic 模型, 非法字段返回 422 而非 500)."""
from __future__ import annotations

import datetime as dt
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from ...db import Task, now
from ...services.tasks import TaskService, parse_due
from ..deps import get_state
from ..state import AppState

router = APIRouter()


class TaskBody(BaseModel):
    title: str = Field(min_length=1, max_length=250)
    notes: str = ""
    due_at: str | None = None


class TaskPatch(BaseModel):
    status: Literal["open", "done", "dropped"] | None = None
    due_at: str | None = None
    snooze_days: float | None = None


def task_dict(t: Task) -> dict:
    return {"id": t.id, "title": t.title, "notes": t.notes, "status": t.status,
            "due_at": t.due_at.isoformat() if t.due_at else None,
            "snoozed_until": t.snoozed_until.isoformat() if t.snoozed_until else None,
            "created_at": t.created_at.isoformat()}


@router.get("/tasks")
async def list_tasks(status: str = "open", st: AppState = Depends(get_state)):
    async with st.sm() as s:
        q = select(Task).order_by(Task.due_at.is_(None), Task.due_at, Task.created_at).limit(200)
        if status != "all":
            q = q.where(Task.status == status)
        rows = (await s.execute(q)).scalars().all()
    return [task_dict(t) for t in rows]


@router.post("/tasks")
async def create_task(body: TaskBody, st: AppState = Depends(get_state)):
    svc = TaskService(st.sm)
    t = await svc.create(body.title, notes=body.notes, due_at=parse_due(body.due_at))
    return task_dict(t)


@router.patch("/tasks/{tid}")
async def update_task(tid: str, body: TaskPatch, st: AppState = Depends(get_state)):
    async with st.sm() as s, s.begin():
        t = await s.get(Task, tid)
        if t is None:
            raise HTTPException(404)
        if body.status is not None:
            t.status = body.status
            t.completed_at = now() if t.status == "done" else None
        if "due_at" in body.model_fields_set:
            t.due_at = parse_due(body.due_at)
        if body.snooze_days is not None:
            t.snoozed_until = now() + dt.timedelta(days=float(body.snooze_days))
        return task_dict(t)
