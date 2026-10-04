"""会话路由: 会话 CRUD 与历史消息."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from ...db import Message, Session_
from ..deps import get_state
from ..state import AppState

router = APIRouter()


class SessionBody(BaseModel):
    title: str | None = Field(default=None, max_length=120)


@router.get("/sessions")
async def list_sessions(st: AppState = Depends(get_state)):
    async with st.sm() as s:
        rows = (await s.execute(
            select(Session_).order_by(Session_.updated_at.desc()).limit(100))
        ).scalars().all()
    return [{"id": r.id, "title": r.title,
             "updated_at": r.updated_at.isoformat()} for r in rows]


@router.post("/sessions")
async def create_session(body: SessionBody, st: AppState = Depends(get_state)):
    async with st.sm() as s, s.begin():
        sess = Session_(title=(body.title or "新对话")[:120])
        s.add(sess)
        await s.flush()
        return {"id": sess.id, "title": sess.title}


@router.delete("/sessions/{sid}")
async def delete_session(sid: str, st: AppState = Depends(get_state)):
    async with st.sm() as s, s.begin():
        sess = await s.get(Session_, sid)
        if sess is None:
            raise HTTPException(404)
        await s.delete(sess)  # messages 由外键 CASCADE 级联删除
    return {"ok": True}


@router.get("/sessions/{sid}/messages")
async def list_messages(sid: str, st: AppState = Depends(get_state)):
    async with st.sm() as s:
        # 取"最近"500 条: 会话可无限增长, 升序+limit 会截走最早一批,
        # 长会话的最近对话将在 API 层永远不可见
        rows = list((await s.execute(
            select(Message).where(Message.session_id == sid)
            .order_by(Message.created_at.desc(), Message.id.desc()).limit(500)
        )).scalars().all())
    rows.reverse()
    return [{"id": m.id, "role": m.role, "content": m.content,
             "emotion": m.emotion, "attachments": m.attachments,
             "created_at": m.created_at.isoformat(),
             "meta": m.meta} for m in rows]
