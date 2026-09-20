"""引擎与会话工厂: SQLite(WAL) + 初始化."""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from . import migrations
from .models import Base


def build_engine(db_path: str | Path) -> AsyncEngine:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", echo=False)

    @event.listens_for(engine.sync_engine, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA synchronous=NORMAL")
        # 手机+电脑同时发消息是常态: 写冲突时等锁而不是直接抛 database is locked
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()

    return engine


async def init_db(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # 关键词检索回退(FTS5); bigram 中文分词由 memory 层负责写入
        await conn.execute(text(
            "CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(content)"
        ))
        await migrations.apply(conn)


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker:
    return async_sessionmaker(engine, expire_on_commit=False)
