"""数据变更广播(T44): 表写入提交后, 经 WS 通知所有客户端 {"type":"change","kinds":[...]}.

界面上的今日/待办/投递箱/记忆/会话列表各读一份接口, 以前靠每个调用点自己记得去刷
哪些视图 —— 聊天收尾只刷了待办, 今日面板要切一次页面才更新; 调度器的后台改动、
手机分享、MCP 这些入口更是连调用点都没有, 界面永远不会自己变。
这里改成从数据源头统一通知: 挂钩在 SQL 语句层而不是逐个 service 打点,
ORM flush、Core 批量 update、以后新加的写入路径一律自动覆盖, 不会"漏接一处就 stale"。

- 只在事务 commit 后才通知(回滚的不发); 事务内写了什么按连接记账, begin 时清零。
- 合并窗口: 一轮对话会连着提交消息/待办/记忆好几笔, 攒一下只广播一次。
- kinds: tasks / events / memories / sessions —— 与前端各视图的数据依赖一一对应。
"""
from __future__ import annotations

import asyncio
import logging
import re

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from .ws import Hub

log = logging.getLogger("echo.changes")

# 两次提交间隔不到这个时间就并成一次广播
COALESCE_SECONDS = 0.12

# 表 → 数据类别。messages 归 sessions: 会话列表按 updated_at 排序, 新消息会改顺序
KIND_OF_TABLE = {
    "tasks": "tasks",
    "events": "events",
    "memories": "memories",
    "sessions": "sessions",
    "messages": "sessions",
}

# 只认语句开头的写关键字: SELECT / PRAGMA / DDL 一律不匹配
_WRITE_RE = re.compile(
    r"^\s*(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM)\s+[\"'`\[]?(\w+)",
    re.IGNORECASE)

_KEY = "echo_changed_kinds"


class ChangeFeed:
    """挂在 AsyncEngine 上的写入侦听器; commit 后把受影响的类别广播给 WS 客户端."""

    def __init__(self, hub: Hub, coalesce: float = COALESCE_SECONDS) -> None:
        self._hub = hub
        self._coalesce = coalesce
        self._pending: set[str] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._drain_task: asyncio.Task | None = None

    def install(self, engine: AsyncEngine) -> None:
        self._loop = asyncio.get_running_loop()
        sync = engine.sync_engine   # AsyncEngine 的事件要挂在它的同步引擎上
        event.listen(sync, "before_cursor_execute", self._on_statement)
        event.listen(sync, "begin", self._on_begin)
        event.listen(sync, "commit", self._on_commit)

    async def close(self) -> None:
        """停机: 收掉还没到点的合并窗口, 不留"Task was destroyed but it is pending"."""
        if self._drain_task is not None:
            self._drain_task.cancel()
            await asyncio.gather(self._drain_task, return_exceptions=True)
            self._drain_task = None

    # ---- SQLAlchemy 事件(都在事件循环线程上被调用) ----

    @staticmethod
    def _on_begin(conn) -> None:
        conn.info.pop(_KEY, None)   # 新事务重新记账; 上一笔回滚的残留也顺手清掉

    @staticmethod
    def _on_statement(conn, cursor, statement, parameters, context, executemany) -> None:
        m = _WRITE_RE.match(statement)
        if m is None:
            return
        kind = KIND_OF_TABLE.get(m.group(1).lower())
        if kind:
            conn.info.setdefault(_KEY, set()).add(kind)

    def _on_commit(self, conn) -> None:
        kinds = conn.info.pop(_KEY, None)
        if not kinds:
            return
        self._pending |= kinds
        # commit 事件在 AsyncSession 的 greenlet 里触发, 本就在循环线程上;
        # 统一走 threadsafe 调度, 将来有线程里的写入也不用改这里
        self._loop.call_soon_threadsafe(self._arm)

    def _arm(self) -> None:
        if self._drain_task is None or self._drain_task.done():
            self._drain_task = self._loop.create_task(self._drain())

    async def _drain(self) -> None:
        await asyncio.sleep(self._coalesce)
        kinds, self._pending = self._pending, set()
        if kinds and self._hub.count:
            await self._hub.broadcast({"type": "change", "kinds": sorted(kinds)})
