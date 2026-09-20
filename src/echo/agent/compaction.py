"""滚动压缩(上下文窗口管理, 参考 Anthropic compaction).

会话消息数超过阈值时, 把检索窗口(max_history)之外的旧消息连同旧摘要
压缩成新摘要; 摘要注入 system prompt —— 长对话不丢早期关键信息也不撑爆上下文。
"""
from __future__ import annotations

import logging

from sqlalchemy import select

from ..db import Message, Session_

log = logging.getLogger("echo.agent.compact")

COMPACT_SYSTEM = ("把这段对话早期内容压缩成不超过300字的摘要, 保留: 关键决定、"
                  "重要事实、待办相关约定、双方的重要观点。直接输出摘要正文。")


async def maybe_compact(cfg, gateway, sessionmaker, session_id: str) -> None:
    threshold = cfg.memory.summarize_after
    try:
        async with sessionmaker() as s:
            sess = await s.get(Session_, session_id)
            if sess is None:
                return
            count = len((await s.execute(
                select(Message.id).where(Message.session_id == session_id)
            )).all())
            if count < threshold:
                return
            old_summary = sess.summary or ""
            # 窗口外的旧消息: 取**靠近窗口的尾部**最多 40 条(旧内容已在摘要里)
            # 取头部的话, 第 41 条到窗口之间那段永远进不了摘要 = 长对话中段黑洞
            rows = (await s.execute(
                select(Message).where(Message.session_id == session_id)
                .order_by(Message.created_at.asc(), Message.id.asc())
                .limit(max(count - cfg.llm.max_history, 0))
            )).scalars().all()
        old_msgs = [m for m in rows if m.role in ("user", "assistant")][-40:]
        if not old_msgs and not old_summary:
            return
        transcript = old_summary and (f"已有摘要:\n{old_summary}\n\n") or ""
        transcript += "\n".join(
            f"{'用户' if m.role == 'user' else 'Echo'}: {m.content[:200]}" for m in old_msgs)
        summary = await gateway.complete(
            [{"role": "system", "content": COMPACT_SYSTEM},
             {"role": "user", "content": transcript}],
            temperature=0.2)
        summary = (summary or "").strip()
        if summary:
            async with sessionmaker() as s, s.begin():
                sess = await s.get(Session_, session_id)
                if sess:
                    sess.summary = summary
    except Exception as e:  # noqa: BLE001
        log.warning("会话压缩失败(不影响对话): %s", e)
