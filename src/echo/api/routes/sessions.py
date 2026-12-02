"""会话路由: 会话 CRUD 与历史消息."""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, tuple_, update

from ...db import Message, Session_
from ..deps import get_state
from ..state import AppState

router = APIRouter()

# 单次拉取上限: 会话可无限增长, 深历史由前端用 before 游标按页回翻(T43)
MSG_PAGE_MAX = 500


class SessionBody(BaseModel):
    title: str | None = Field(default=None, max_length=120)


@router.get("/sessions")
async def list_sessions(st: AppState = Depends(get_state)):
    async with st.sm() as s:
        rows = (await s.execute(
            select(Session_).where(Session_.kind != "inbox")
            .order_by(Session_.updated_at.desc()).limit(100))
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


class SessionRenameBody(BaseModel):
    title: str = Field(min_length=1, max_length=120)


@router.patch("/sessions/{sid}")
async def rename_session(sid: str, body: SessionRenameBody, st: AppState = Depends(get_state)):
    """重命名(同 ZCode: 双击行 / 右键菜单)。只改标题, 不动 updated_at ——
    模型上 updated_at 带 onupdate, 不显式钉住的话改个名就会被顶到"最近"的最前面。"""
    title = " ".join(body.title.replace("\r", " ").replace("\n", " ").split())
    if not title:
        raise HTTPException(400, "标题不能为空")
    async with st.sm() as s, s.begin():
        res = await s.execute(
            update(Session_).where(Session_.id == sid)
            .values(title=title, updated_at=Session_.updated_at))
        if res.rowcount == 0:
            raise HTTPException(404)
    return {"id": sid, "title": title}


@router.get("/sessions/inbox")
async def get_inbox_session(st: AppState = Depends(get_state)):
    """手机投递(share.js)的落点: 拿投递会话 id(缺则建, kind=inbox)。
    inbox 不进会话列表(T43), 手机分享与主动提醒落同一本账, 均经此入口定位。"""
    from ...services.triggers import ensure_inbox

    inbox = await ensure_inbox(st.sm)   # 传工厂本身, ensure_inbox 内部自开事务
    return {"id": inbox.id, "title": inbox.title}


@router.delete("/sessions/{sid}")
async def delete_session(sid: str, st: AppState = Depends(get_state)):
    async with st.sm() as s, s.begin():
        sess = await s.get(Session_, sid)
        if sess is None:
            raise HTTPException(404)
        await s.delete(sess)  # messages 由外键 CASCADE 级联删除
    return {"ok": True}


@router.get("/sessions/{sid}/messages")
async def list_messages(sid: str, st: AppState = Depends(get_state),
                        limit: int = Query(default=MSG_PAGE_MAX, ge=1, le=MSG_PAGE_MAX),
                        before_at: str | None = None,
                        before_id: str | None = None):
    """默认取"最近"500 条(升序+limit 会截走最早一批, 最近对话会失踪)。
    带 before_at(+before_id) 时取该游标之前更早的一页 —— created_at 只精确到秒
    (db.now 去微秒), 同秒消息靠 id 决胜, 所以游标必须是 (时间, id) 二元组。"""
    q = select(Message).where(Message.session_id == sid)
    if before_at is not None:
        try:
            ts = dt.datetime.fromisoformat(before_at)
        except ValueError as e:
            raise HTTPException(422, "before_at 不是合法的 ISO 时间") from e
        if before_id:
            q = q.where(tuple_(Message.created_at, Message.id) < (ts, before_id))
        else:
            q = q.where(Message.created_at < ts)
    async with st.sm() as s:
        rows = list((await s.execute(
            q.order_by(Message.created_at.desc(), Message.id.desc()).limit(limit)
        )).scalars().all())
    rows.reverse()
    return [{"id": m.id, "role": m.role, "content": m.content,
             "emotion": m.emotion, "attachments": m.attachments,
             "created_at": m.created_at.isoformat(),
             "meta": m.meta} for m in rows]
