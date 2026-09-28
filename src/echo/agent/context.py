"""上下文组装: system prompt 与对话历史的构建.

每次对话的 system = 人设 + 情绪协议 + 时间 + 会话摘要 + 用户画像 + 相关记忆 + 待办摘要。
历史窗口取最近 max_history 条; 更早内容靠滚动摘要(compaction)补入。
记忆注入带可信度标记(T33): 只有 confirmed/corrected 直陈, 其余前缀"（未确认）";
同主题近似重复的条目只注入得分最高的一条, 措辞分级提示随注入给出。
"""
from __future__ import annotations

import datetime as dt
import difflib

from sqlalchemy import select

from ..db import Message, Session_, Task, now
from ..services.events import EventService
from ..services.tasks import TaskService
from .emotion import EMOTION_RULE

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

_SAME_TOPIC_RATIO = 0.55  # 内容相似度阈值: 视为同主题, 只注入一条(T33)

_HINT_UNCONFIRMED = ("(注: 标注（未确认）/（存疑）/（已放下）的记忆分别未必可靠/被你质疑过/被你搁置过, "
                     "提及时请用「我记得你之前提过…如果不对请纠正我」的句式, 不要当成既定事实; "
                     "用户当轮明确纠正时立即修正记忆, 而不是只口头回应。)")

# 追加在"被用户打断的那条回复"末尾。用括号注记而不是改写正文, 是为了让历史文本本身保持原样。
_INTERRUPTED_NOTE = "\n(以上这条回复被用户中途打断了, 并没有说完; 不要当成结论接着往下说。)"


def _mem_line(m) -> str:
    """一条记忆的注入行: 可信度标记(T33).

    状态优先于 last_confirmed_at——确认过之后又被存疑/放下的记忆,
    不能因为曾确认过就直陈, 用户最近的动作才是最新事实。
    """
    status = getattr(m, "status", "unconfirmed") or "unconfirmed"
    if status == "shelved":
        return f"- （已放下）{m.content}"
    if status == "unsure":
        return f"- （存疑）{m.content}"
    if status in ("confirmed", "corrected") or getattr(m, "last_confirmed_at", None):
        return f"- {m.content}"
    return f"- （未确认）{m.content}"


def _dedupe_same_topic(memories: list) -> list:
    """同主题近似重复只留一条(列表已按得分降序 → 保留分高者)(T33)."""
    kept: list = []
    for m in memories:
        if not any(difflib.SequenceMatcher(None, m.content, k.content).ratio() >= _SAME_TOPIC_RATIO
                   for k in kept):
            kept.append(m)
    return kept


class ContextBuilder:
    def __init__(self, cfg, memory, sessionmaker):
        self.cfg = cfg
        self.memory = memory
        self.sm = sessionmaker
        self.tasks = TaskService(sessionmaker)

    async def _task_summary(self) -> str:
        async with self.sm() as s:
            tasks = list((await s.execute(
                select(Task).where(Task.status == "open")
                .order_by(Task.due_at.is_(None), Task.due_at, Task.created_at)
            )).scalars().all())
        if not tasks:
            return ""
        t0 = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        lines = []
        for t in tasks[:20]:
            if t.snoozed_until and t.snoozed_until > now():
                tag = f"(延后至{t.snoozed_until:%m-%d})"
            elif t.due_at is None:
                tag = "(无时间)"
            elif t.due_at < t0:
                tag = f"(已过期 {t.due_at:%m-%d})"
            else:
                tag = f"({t.due_at:%m-%d %H:%M})" if t.due_at.time() else f"({t.due_at:%m-%d})"
            lines.append(f"- [{t.id[:8]}] {t.title} {tag}")
        return "【用户当前待办】\n" + "\n".join(lines)

    async def build_system(self, session_id: str, user_text: str) -> str:
        n = dt.datetime.now()
        parts = [
            self.cfg.persona.style,
            EMOTION_RULE,
            f"【现在时间】{n:%Y-%m-%d} {WEEKDAYS[n.weekday()]} {n:%H:%M}",
        ]
        # 会话早期内容的滚动摘要(上下文压缩, Anthropic compaction 模式)
        async with self.sm() as s:
            sess = await s.get(Session_, session_id)
            if sess and sess.summary:
                parts.append(f"【本会话早期内容摘要】\n{sess.summary}")
        profiles = _dedupe_same_topic(await self.memory.profiles())
        hits = await self.memory.search(user_text, k=self.cfg.memory.retrieval_k)
        rel = _dedupe_same_topic(
            [m for m, _ in hits if m.id not in {p.id for p in profiles}]) if hits else []
        lines = [_mem_line(m) for m in profiles + rel]
        has_unconfirmed = any(ln.startswith("- （") for ln in lines)  # 任一降信标注都给措辞提示
        if profiles:
            parts.append("【关于用户的长期画像】\n" + "\n".join(_mem_line(m) for m in profiles))
        if rel:
            parts.append("【与本次对话相关的记忆】\n" + "\n".join(_mem_line(m) for m in rel))
            await self.memory.mark_recalled([m.id for m in rel])  # 召回追踪(T30)
        if has_unconfirmed:
            parts.append(_HINT_UNCONFIRMED)  # 措辞分级提示: 有未确认条目才给(T33)
        ts = await self._task_summary()
        if ts:
            parts.append(ts)
        cal = await self._event_summary()
        if cal:
            parts.append(cal)
        parts.append("需要增删改待办时, 使用提供的工具而不是只口头描述。")
        return "\n\n".join(parts)

    async def _event_summary(self) -> str:
        """近期日程(T35): 时间事实(生日/例会/汇报)注入, 模型能自然提起"今天有什么"."""
        rows = await EventService(self.sm).upcoming(days=7, limit=5)
        if not rows:
            return ""
        lines = []
        for e in rows:
            cycle = {"weekly": "每周", "monthly": "每月", "yearly": "每年"}.get(e.recur, "")
            tag = f"{e.at:%m-%d %H:%M}" if e.at.time() else f"{e.at:%m-%d}"
            lines.append(f"- {e.title}({cycle}{tag})" if cycle else f"- {e.title}({tag})")
        return "【近期日程(时间事实, 不是待办)】\n" + "\n".join(lines)

    async def history(self, session_id: str) -> list[Message]:
        async with self.sm() as s:
            rows = (await s.execute(
                select(Message).where(Message.session_id == session_id)
                .order_by(Message.created_at.desc(), Message.id.desc())
                .limit(self.cfg.llm.max_history)
            )).scalars().all()
        return list(reversed(rows))

    @staticmethod
    def history_item(m: Message) -> dict | None:
        content = m.content
        if m.role == "assistant" and m.meta:
            if m.meta.get("had_tools"):
                content = content or "(操作了待办)"
            # 被打断的回复停在半句上。原样喂回去, 模型会把自己的半截话当成说完了的定论,
            # 顺着那个口气往下编 —— 对一个以记忆为核心的助手, 这类错会累积。
            if m.meta.get("interrupted"):
                content = (content or "") + _INTERRUPTED_NOTE
        if not content:
            return None
        return {"role": "user" if m.role in ("user", "system") else "assistant", "content": content}
