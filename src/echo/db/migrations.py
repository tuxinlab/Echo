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

LATEST_SCHEMA_VERSION = 10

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
    (4, "双时态记忆(ADR-010): 生效区间/置信度/取代链/召回追踪", (
        "ALTER TABLE memories ADD COLUMN occurred_at DATETIME",
        "ALTER TABLE memories ADD COLUMN valid_from DATETIME",
        "ALTER TABLE memories ADD COLUMN valid_until DATETIME",
        "ALTER TABLE memories ADD COLUMN confidence REAL DEFAULT 0.8",
        "ALTER TABLE memories ADD COLUMN supersedes_id VARCHAR(36)",
        "ALTER TABLE memories ADD COLUMN last_recalled_at DATETIME",
        "ALTER TABLE memories ADD COLUMN recall_count INTEGER DEFAULT 0",
        "ALTER TABLE memories ADD COLUMN last_confirmed_at DATETIME",
        "CREATE INDEX IF NOT EXISTS ix_memories_supersedes_id ON memories (supersedes_id)",
        # 存量记忆视为"自记录起一直有效"
        "UPDATE memories SET valid_from = created_at WHERE valid_from IS NULL",
    )),
    (5, "记忆审计状态机(T30): status/created_by", (
        "ALTER TABLE memories ADD COLUMN status VARCHAR(16) DEFAULT 'unconfirmed'",
        "ALTER TABLE memories ADD COLUMN created_by VARCHAR(16) DEFAULT 'extract'",
    )),
    (6, "事件表(T35): 时间事实与待办分轨——生日/例会/汇报, 周期事件滚动推进", (
        """CREATE TABLE IF NOT EXISTS events (
            id VARCHAR(36) PRIMARY KEY,
            title VARCHAR(256) NOT NULL,
            notes TEXT NOT NULL,
            at DATETIME NOT NULL,
            recur VARCHAR(16) NOT NULL,
            created_from_message_id VARCHAR(36),
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        )""",
        "CREATE INDEX IF NOT EXISTS ix_events_at ON events (at)",
    )),
    (7, "意图生命周期(T34): memories.shelve_count(连续放下计数, ≥2 自动 shelved)", (
        "ALTER TABLE memories ADD COLUMN shelve_count INTEGER DEFAULT 0",
    )),
    (8, "记忆维护: embedding_model 向量指纹(换模型检测重嵌) / last_reviewed_at(反思轮转复审)", (
        "ALTER TABLE memories ADD COLUMN embedding_model VARCHAR(128)",
        "ALTER TABLE memories ADD COLUMN last_reviewed_at DATETIME",
    )),
    (9, "会话分型(T43): sessions.kind(普通聊天/提醒投递) —— 主动提醒不再以会话身份出现在列表", (
        "ALTER TABLE sessions ADD COLUMN kind VARCHAR(16) DEFAULT 'chat'",
        # 存量「Echo 提醒」按标题回标(与 triggers.INBOX_TITLE 对应, 此处内联字面量防循环导入)
        "UPDATE sessions SET kind = 'inbox' WHERE title = 'Echo 提醒'",
    )),
    (10, "会话级模型选择(T57): sessions.provider/model/thinking —— 空 = 继承全局默认", (
        "ALTER TABLE sessions ADD COLUMN provider VARCHAR(40) DEFAULT ''",
        "ALTER TABLE sessions ADD COLUMN model VARCHAR(128) DEFAULT ''",
        "ALTER TABLE sessions ADD COLUMN thinking VARCHAR(16) DEFAULT ''",
    )),
]


# 只有这两类错误算"已经迁移过了"可以跳过; 其余必须抛出中断启动,
# 否则半个 schema 也会被记成已迁移到 LATEST(账面与真实结构不一致, 之后无从修复)。
_IDEMPOTENT_MARKS = ("duplicate column name", "already exists")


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
            except Exception as e:  # noqa: BLE001
                if any(mark in str(e).lower() for mark in _IDEMPOTENT_MARKS):
                    log.debug("迁移 v%d 幂等跳过: %s", version, ddl)
                    continue
                raise RuntimeError(
                    f"schema 迁移 v{version}({desc}) 失败, 已中止启动: {e}") from e
        log.info("schema 迁移 v%d 已应用: %s", version, desc)
    if current < LATEST_SCHEMA_VERSION:
        await conn.execute(text(f"PRAGMA user_version = {LATEST_SCHEMA_VERSION}"))
