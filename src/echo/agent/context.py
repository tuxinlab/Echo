"""上下文组装: system prompt 与对话历史的构建.

每次对话的 system = 人设 + 情绪协议 + 时间 + 会话摘要 + 用户画像 + 相关记忆 + 待办摘要。
历史窗口取最近 max_history 条; 更早内容靠滚动摘要(compaction)补入。
记忆注入带可信度标记(T33): 只有 confirmed/corrected 直陈, 其余前缀"（未确认）";
同主题近似重复的条目只注入得分最高的一条, 措辞分级提示随注入给出。
每条记忆带 8 位短 id 引用标记(T38): 模型复述记忆内容时在句尾标注, 前端渲染成
可确认/存疑的记忆卡片 —— 审计从事后翻面板变成对话内顺手反馈。
会话内去重(T36): 近两轮已注入的相关记忆不再重复注入(刚说过的话还在历史窗口里),
既省 token 又不显复读; mark_recalled 只对真正注入的条目计数, recall_count 不再逐轮通胀。
注入预算(T40): 画像+相关记忆合计不超 _MEMORY_BUDGET_CHARS —— 相关记忆优先保,
画像按重要度降序填剩余预算, 常驻块不随记忆库变大无限变肥。
"""
from __future__ import annotations

import datetime as dt
import difflib
import logging

from sqlalchemy import select

from ..db import Message, Session_, Task, now
from ..memory import prompts as mem_prompts
from ..services.events import EventService
from ..services.tasks import TaskService
from .emotion import EMOTION_RULE

log = logging.getLogger("echo.context")

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

_SAME_TOPIC_RATIO = 0.55  # 内容相似度阈值: 视为同主题, 只注入一条(T33)
_REPEAT_SKIP_TURNS = 2    # 会话内去重: 近 N 轮注入过的相关记忆不再重复注入(T36)
_REWRITE_TRIGGER = 0.5    # 查询改写触发线: 原话检索的最高分低于此 → 改写补搜(T36)
_REWRITE_MIN_CHARS = 6    # 短于此的纯语气词不值得花一次 LLM 调用
_MEMORY_BUDGET_CHARS = 1200  # 记忆注入总预算(T40, 画像+相关): 每轮常驻块要有顶, 不随库无限变肥

_HINT_UNCONFIRMED = ("(注: 标注（未确认）/（存疑）/（已放下）的记忆分别未必可靠/被你质疑过/被你搁置过, "
                     "提及时请用「我记得你之前提过…如果不对请纠正我」的句式, 不要当成既定事实; "
                     "用户当轮明确纠正时立即修正记忆, 而不是只口头回应。)")


def _reply_lang_rule(reply_lang: str) -> str:
    """T53 回复语言: 界面切英文时追加一条显式指令(人设 style 默认写死"回复用中文").
    空值 = 跟随界面(前端 setLang 会同步写 persona.reply_lang), 这里只处理已知值;
    人设里用户自写的语言要求优先级更高 —— 本段明确"除非人设另有要求"."""
    lang = (reply_lang or "").strip().lower()
    if not lang:
        return ""
    if lang.startswith("en"):
        return ("【回复语言】除非上面的人设另有明确要求, 一律用英文回复; "
                "界面语言已切到英文, 用户期望英文。")
    if lang.startswith("zh"):
        return "【回复语言】除非上面的人设另有明确要求, 一律用中文回复。"
    return ""

_CITE_HINT = ("(引用记忆时, 在提到某条记忆内容的句子末尾标注它的编号, 形如 [m:ab12cd34], "
              "界面会渲染成可确认的记忆卡片; 没有用到记忆就不要标。)")

# 追加在"被用户打断的那条回复"末尾。用括号注记而不是改写正文, 是为了让历史文本本身保持原样。
_INTERRUPTED_NOTE = "\n(以上这条回复被用户中途打断了, 并没有说完; 不要当成结论接着往下说。)"


def _mem_line(m) -> str:
    """一条记忆的注入行: 8 位引用标记(T38) + 可信度标记(T33).

    状态优先于 last_confirmed_at——确认过之后又被存疑/放下的记忆,
    不能因为曾确认过就直陈, 用户最近的动作才是最新事实。
    """
    ref = getattr(m, "id", "") or ""
    tag = f"[m:{ref[:8]}] " if ref else ""
    status = getattr(m, "status", "unconfirmed") or "unconfirmed"
    if status == "shelved":
        return f"- {tag}（已放下）{m.content}"
    if status == "unsure":
        return f"- {tag}（存疑）{m.content}"
    if status in ("confirmed", "corrected") or getattr(m, "last_confirmed_at", None):
        return f"- {tag}{m.content}"
    return f"- {tag}（未确认）{m.content}"


def _dedupe_same_topic(memories: list) -> list:
    """同主题近似重复只留一条(列表已按得分降序 → 保留分高者)(T33)."""
    kept: list = []
    for m in memories:
        if not any(difflib.SequenceMatcher(None, m.content, k.content).ratio() >= _SAME_TOPIC_RATIO
                   for k in kept):
            kept.append(m)
    return kept


class ContextBuilder:
    def __init__(self, cfg, memory, sessionmaker, gateway=None):
        self.cfg = cfg
        self.memory = memory
        self.sm = sessionmaker
        self.gw = gateway  # 查询改写用(T36); None 时跳过改写(单测/工具场景)
        self.tasks = TaskService(sessionmaker)
        # 会话内去重状态(T36): session_id -> {mid: 注入时的轮次号}
        self._turn: dict[str, int] = {}
        self._injected: dict[str, dict[str, int]] = {}

    async def _maybe_rewrite(self, user_text: str, hits: list) -> list:
        """查询改写(T36): 原话检索无果时, 用 utility 档把口语改写成检索关键词补搜一轮。

        "那还是算了吧""我上次说的那个怎么样了"这类消息几乎带不出检索信号——
        按原话搜出来的是弱命中或空手。触发条件(三者同时): 开关开 / 最高分过弱 /
        文本够长(纯语气词不值得花一次 LLM)。改写失败静默回退原结果: 宁可少召回,
        不能让改写拖死首字延迟或把无关记忆塞进上下文。
        """
        if not self.cfg.memory.query_rewrite or self.gw is None:
            return hits
        top = max((sc for _, sc in hits), default=0.0)
        if top >= _REWRITE_TRIGGER or len(user_text.strip()) < _REWRITE_MIN_CHARS:
            return hits
        try:
            kw = (await self.gw.complete(
                [{"role": "system", "content": mem_prompts.QUERY_REWRITE_SYSTEM},
                 {"role": "user", "content": user_text}], temperature=0.1) or "").strip()
        except Exception as e:  # noqa: BLE001
            log.warning("检索改写失败(回退原话结果): %s", e)
            return hits
        if not kw or kw == user_text or len(kw) > 64:
            return hits
        try:
            extra = await self.memory.search(kw, k=self.cfg.memory.retrieval_k)
        except Exception as e:  # noqa: BLE001
            log.warning("改写后检索失败(回退原话结果): %s", e)
            return hits
        seen = {m.id for m, _ in hits}
        merged = list(hits) + [(m, sc) for m, sc in extra if m.id not in seen]
        if len(merged) > len(hits):
            log.info("检索改写:「%s」→「%s」, 补召回 %d 条",
                     user_text[:40], kw[:40], len(merged) - len(hits))
        return merged[: self.cfg.memory.retrieval_k * 2]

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
            _reply_lang_rule(self.cfg.persona.reply_lang),
            EMOTION_RULE,
            f"【现在时间】{n:%Y-%m-%d} {WEEKDAYS[n.weekday()]} {n:%H:%M}",
        ]
        parts = [p for p in parts if p]   # 空段(如未设回复语言)不占位
        # 会话早期内容的滚动摘要(上下文压缩, Anthropic compaction 模式)
        async with self.sm() as s:
            sess = await s.get(Session_, session_id)
            if sess and sess.summary:
                parts.append(f"【本会话早期内容摘要】\n{sess.summary}")
        profiles = _dedupe_same_topic(await self.memory.profiles())
        hits = await self.memory.search(user_text, k=self.cfg.memory.retrieval_k)
        hits = await self._maybe_rewrite(user_text, hits)  # 原话检索无果 → 关键词补搜(T36)
        # 会话内去重(T36): 近两轮注入过的不再重复 —— 内容还在历史窗口里, 重复注入
        # 费 token 又显复读, 还把 recall_count 逐轮吹起来。不设"高分例外":
        # FTS 回退路径的分数以时近+重要为主, 与语义相关度不同量纲, 阈值挡不住;
        # 连续追问同一件事靠历史窗口就够, 隔两轮自然回归。
        turn_no = self._turn.get(session_id, 0) + 1
        self._turn[session_id] = turn_no
        injected = self._injected.setdefault(session_id, {})
        recently = {mid for mid, t in injected.items() if turn_no - t < _REPEAT_SKIP_TURNS}
        if len(injected) > 64:  # 防涨: 只留最近的注入记录
            self._injected[session_id] = {
                mid: t for mid, t in injected.items() if turn_no - t <= 64}
            injected = self._injected[session_id]
        ranked = [(m, sc) for m, sc in hits if m.id not in {p.id for p in profiles}]
        rel = _dedupe_same_topic(
            [m for m, sc in ranked if m.id not in recently]) if ranked else []
        # 注入预算(T40): 记忆块每轮常驻 system, 不能随库变大无限变肥 ——
        # 相关记忆优先保(它是为这轮问题挑的), 画像按重要度降序填剩余预算;
        # 被挤出的画像下一轮还会再争(检索命中时走 rel 回来)。
        # 被裁的画像仍参与 ranked 的排除: 画像区没有的条目不该从相关区钻回来。
        rel = rel[: self.cfg.memory.retrieval_k]
        rel_lines = [_mem_line(m) for m in rel]
        budget = _MEMORY_BUDGET_CHARS - sum(len(ln) for ln in rel_lines)
        kept_profiles: list = []
        if budget > 0:
            for m in sorted(profiles, key=lambda x: (
                    -(x.importance or 5),
                    -(x.updated_at.timestamp() if x.updated_at else 0.0))):
                ln = _mem_line(m)
                if len(ln) > budget:
                    continue  # 这条塞不下: 换下一条试试(短的画像还能进)
                kept_profiles.append(m)
                budget -= len(ln)
        profile_lines = [_mem_line(m) for m in kept_profiles]
        has_unconfirmed = any("（" in ln[:16]
                              for ln in profile_lines + rel_lines)  # 任一降信标注都给措辞提示
        if kept_profiles:
            parts.append("【关于用户的长期画像】\n" + "\n".join(profile_lines))
        if rel:
            parts.append("【与本次对话相关的记忆】\n" + "\n".join(rel_lines))
            await self.memory.mark_recalled([m.id for m in rel])  # 召回追踪(T30, 只计真正注入)
            injected.update({m.id: turn_no for m in rel})
        if kept_profiles or rel:
            parts.append(_CITE_HINT)  # 引用标记说明(T38)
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
