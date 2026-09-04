"""schema 迁移机制: PRAGMA user_version + 顺序迁移表.

规则:
- 新库: create_all 直接建出最新结构, 迁移语句全部写成幂等(重复执行无害), user_version 直接推到 LATEST。
- 旧库: user_version < LATEST 时按序补跑缺失迁移。
- 只增不改: 加列/加表走新迁移条目; 改列需写"建新表→拷数据→改名"的重建迁移。
- 纯 SQL 之外的数据迁移(如 P2 的 mem0 记忆导入)走 `echo migrate` 显式命令, 不混入自动迁移。
"""
from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

log = logging.getLogger("echo.db.migrations")

LATEST_SCHEMA_VERSION = 3

# (目标版本, 描述, SQL 语句) — 按 target 升序排列
MIGRATIONS: list[tuple[int, str, tuple[str, ...]]] = [
    (1, "旧库补列: memories.importance / sessions.summary", (
        "ALTER TABLE memories ADD COLUMN importance INTEGER DEFAULT 5",
        "ALTER TABLE sessions ADD COLUMN summary TEXT DEFAULT ''",
    )),
    (2, "mem0 后端: memories.mem0_id 目录映射列", (
        "ALTER TABLE memories ADD COLUMN mem0_id VARCHAR(64)",
        "CREATE INDEX IF NOT EXISTS ix_memories_mem0_id ON memories (mem0_id)",
    )),
    (3, "主动性: memories.mention_count(意图提及计数) / tasks.snooze_count(连延计数)", (
        "ALTER TABLE memories ADD COLUMN mention_count INTEGER DEFAULT 1",
        "ALTER TABLE tasks ADD COLUMN snooze_count INTEGER DEFAULT 0",
    )),
]


async def apply(conn: AsyncConnection) -> None:
    """把数据库结构推进到 LATEST_SCHEMA_VERSION."""
    row = (await conn.execute(text("PRAGMA user_version"))).fetchone()
    current = int(row[0]) if row else 0
    for version, desc, stmts in MIGRATIONS:
        if version <= current:
            continue
        for ddl in stmts:
            try:
                await conn.execute(text(ddl))
            except Exception:  # noqa: BLE001  列/表已存在 → 幂等跳过
                log.debug("迁移 v%d 幂等跳过: %s", version, ddl)
        log.info("schema 迁移 v%d 已应用: %s", version, desc)
    if current < LATEST_SCHEMA_VERSION:
        await conn.execute(text(f"PRAGMA user_version = {LATEST_SCHEMA_VERSION}"))
