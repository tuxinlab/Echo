"""数据库: SQLAlchemy 2.0 async + SQLite(WAL) + FTS5."""
from __future__ import annotations

import datetime as dt
import uuid
from pathlib import Path
from typing import Optional

from sqlalchemy import (JSON, Boolean, DateTime, ForeignKey, Integer,
                        LargeBinary, String, Text, event, text)
from sqlalchemy.ext.asyncio import (AsyncEngine, async_sessionmaker,
                                    create_async_engine)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now() -> dt.datetime:
    return dt.datetime.now().replace(microsecond=0)


def new_id() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


class Session_(Base):
    __tablename__ = "sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(128), default="新对话")
    summary: Mapped[str] = mapped_column(Text, default="")  # 早期消息的滚动摘要(上下文压缩)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant | system
    content: Mapped[str] = mapped_column(Text, default="")
    emotion: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    attachments: Mapped[Optional[list]] = mapped_column(JSON, nullable=True)  # [{id,name,mime}]
    meta: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, index=True)


class Memory(Base):
    __tablename__ = "memories"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(16), default="fact")  # fact | profile | episode
    content: Mapped[str] = mapped_column(Text)
    source_message_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    embedding: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    importance: Mapped[int] = mapped_column(Integer, default=5)  # 1-10, 检索打分因子
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(256))
    notes: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="open")  # open|done|dropped
    due_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True, index=True)
    snoozed_until: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=2)  # 1高 2中 3低
    created_from_message_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now, onupdate=now)
    completed_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


class Attachment(Base):
    __tablename__ = "attachments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # sha256 hex
    mime: Mapped[str] = mapped_column(String(128), default="application/octet-stream")
    size: Mapped[int] = mapped_column(Integer, default=0)
    path: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class Device(Base):
    """预留: 多设备令牌. V0.1 认证走 config.auth.tokens."""
    __tablename__ = "devices"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(64), default="")
    token_hash: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=now)
    last_active_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


def build_engine(db_path: str | Path) -> AsyncEngine:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", echo=False)

    @event.listens_for(engine.sync_engine, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()

    return engine


async def init_db(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # 关键词检索回退(FTS5). bigram 中文分词由 memory.py 负责写入.
        await conn.execute(text(
            "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(content)"
        ))
        # 轻量迁移: 旧库补列(新库由 create_all 直接建好, 重复列报错忽略)
        for ddl in ("ALTER TABLE memories ADD COLUMN importance INTEGER DEFAULT 5",
                    "ALTER TABLE sessions ADD COLUMN summary TEXT DEFAULT ''"):
            try:
                await conn.execute(text(ddl))
            except Exception:  # noqa: BLE001  duplicate column
                pass


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker:
    return async_sessionmaker(engine, expire_on_commit=False)
