"""持久层: SQLAlchemy 2.0 async + SQLite(WAL) + FTS5.

分层约定:
- models.py  表定义(ORM), 不含查询逻辑
- engine.py  引擎/会话工厂/建库初始化
- migrations PRAGMA user_version 顺序迁移
业务代码统一 `from echo.db import ...`。
"""
from .engine import build_engine, init_db, make_sessionmaker
from .models import (
    Attachment,
    Base,
    Device,
    Event,
    Memory,
    Message,
    Session_,
    Task,
    new_id,
    now,
)

__all__ = [
    "Attachment", "Base", "Device", "Event", "Memory", "Message", "Session_", "Task",
    "build_engine", "init_db", "make_sessionmaker", "new_id", "now",
]
