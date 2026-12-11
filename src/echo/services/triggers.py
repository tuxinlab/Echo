"""触发器与主动性引擎: 到点由 Echo 主动组装上下文生成消息, 经打扰预算门送达.

主动性分级(ADR-009):
- P0 硬提醒: 待办到期/逾期(规则触发, 必达, 不限额)          → 需 level>=2
- P1 节律:   早报/晚报/自定义 daily 触发器(固定时刻每日一次) → 需 level>=3
- P2 软打扰: 模型判断的主动唠叨(每日限额+冷却)              → 需 level>=4
预算门只管"送达"(WS 广播/推送); 消息本身永远写入「Echo 提醒」会话, 打开就能查。
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from pathlib import Path

from sqlalchemy import or_, select, update

from ..agent import WEEKDAYS
from ..config import Config
from ..db import Event, Memory, Message, Session_, Task, new_id, now
from ..fsio import atomic_write_text
from ..llm import LLMGateway
from ..memory import create_memory_backend
from .events import roll_recurring
from .push import send_push

log = logging.getLogger("echo.scheduler")

INBOX_TITLE = "Echo 提醒"

STYLES = {
    "morning_brief": (
        "现在是早晨。根据用户的待办和记忆, 给用户写一小封早安的信, 2-4 句: "
        "用散文说, 不要列清单、不要分点、不要表情符号和标题, 像放在桌上的一张字条。"
        "内容: 今天/近期有什么要做的、有没有被搁置很久的事、一句轻松的问候。像贴身管家, 简洁不说教。"
        "上下文里若有「反复提起的意向」「很久没提的话题」「已延后多次的待办」, 挑最值得的一两条自然带进句子里, "
        "不强行全提; 对已延后 4 次以上的待办, 关心地问一句是想继续安排还是可以先放下, 不指责。"
    ),
    "evening_review": (
        "现在是晚上。根据用户的待办和记忆, 用 2-4 句话做轻松的晚间复盘: "
        "今天完成了什么(如有)、明天最重要的一两件事、一句放松的晚安。不制造焦虑。"
    ),
    "daily_plan": (
        "现在是早晨规划时间。根据用户的待办给出今日安排建议, 2-3 句话: "
        "先做哪件、再做什么、哪些可以缓, 像贴身管家帮皇上安排一天的日程, 不说教。"
    ),
}

# ---- 打扰预算(ADR-009) ------------------------------------------------
MIN_LEVEL = {"p0": 2, "p1": 3, "p2": 4}  # 各级消息送达所需的最低主动性等级


def gate(cfg: Config, level: str) -> bool:
    """预算门: 是否允许送达(广播/推送). 配置文档承诺"1 视同 2(仅 P0)", 这里兑现."""
    level_now = 2 if cfg.proactivity.level == 1 else cfg.proactivity.level
    return level_now >= MIN_LEVEL.get(level, 99)


def p2_allow(cfg: Config, state: dict, n: dt.datetime) -> bool:
    """P2 软打扰限额: 当日条数上限(level4=1条, level5=2条) + 冷却间隔."""
    rec = state.get("p2")
    if not isinstance(rec, dict):  # 旧账本可能被同名触发器污染过, 别让预算门崩
        rec = {}
    if rec.get("date") != f"{n:%Y-%m-%d}":
        return True
    limit = 1 if cfg.proactivity.level <= 4 else 2
    if rec.get("count", 0) >= limit:
        return False
    last = rec.get("last")
    if last:
        try:
            if n - dt.datetime.fromisoformat(last) < dt.timedelta(
                    hours=cfg.proactivity.p2_cooldown_hours):
                return False
        except ValueError:
            pass
    return True


def p2_record(state: dict, state_path: Path, n: dt.datetime) -> None:
    """记一笔 P2 送达(预算账本持久化到 triggers_state.json)."""
    rec = state.get("p2")
    if not isinstance(rec, dict) or rec.get("date") != f"{n:%Y-%m-%d}":
        rec = {"date": f"{n:%Y-%m-%d}", "count": 0}
    rec["count"] = rec.get("count", 0) + 1
    rec["last"] = n.isoformat()
    state["p2"] = rec
    _save_state(state_path, state)


def _load_state(path: Path) -> dict:
    """读打扰预算账本. 损坏/结构异常必须告警: 静默返回 {} 等于当日限额清零、
    "当天已提醒"标记丢失(同一条待办可能再收到第二次提醒)。"""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        log.warning("触发器账本无法解析(%s), 本日按空账本运行: %s", e, path)
        return {}
    if not isinstance(data, dict):
        log.warning("触发器账本不是 JSON 对象, 本日按空账本运行: %s", path)
        return {}
    return data


# 送达账本(T61)在账本 JSON 里的键。定义在 _save_state 之前: 后者要引用它。
# 只由 record/load/unread/ack 四个函数读写; 调度内存账不持有它(见 _save_state)。
DELIVERY_KEY = "delivery"


def _save_state(path: Path, state: dict) -> None:
    """原子替换: 直接覆盖写若遇崩溃/断电会留下半截 JSON, 下次启动账本即报废.

    调度循环的内存账不认领 delivery 段(T61): 传入账没有这个键时, 落盘前把盘上
    的送达账本并回来 —— 调度整本覆写才不会把设置页刚 ack 的已读标记抹掉。
    传入账自带 delivery(record/ack 的场景)则原样写, 不被盘上旧值冲掉;
    且不做原地变更 —— 否则盘上副本会滞留在调度循环的内存账里, 下次落账又反过来
    冲掉送达侧的新值。"""
    disk = _load_state(path)
    if DELIVERY_KEY in disk and DELIVERY_KEY not in state:
        state = {**state, DELIVERY_KEY: disk[DELIVERY_KEY]}
    atomic_write_text(path, json.dumps(state, ensure_ascii=False, indent=1))


async def _build_context(cfg: Config, gw: LLMGateway, sessionmaker, memory=None) -> str:
    t0 = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    n = dt.datetime.now()
    async with sessionmaker() as s:
        tasks = list((await s.execute(
            select(Task).where(Task.status == "open")
            .order_by(Task.due_at.is_(None), Task.due_at).limit(15)
        )).scalars().all())
        memories = list((await s.execute(
            select(Memory).where(Memory.active, Memory.valid_until.is_(None),
                                 Memory.status != "shelved")  # 简报不引用已被取代/已放下的记忆(T33/T34)
            .order_by(Memory.updated_at.desc()).limit(8)
        )).scalars().all())
        events = list((await s.execute(
            select(Event).where(Event.at >= t0,
                                Event.at < t0 + dt.timedelta(days=2))
            .order_by(Event.at).limit(5))).scalars().all())
    lines = [f"今天是 {n:%Y-%m-%d} {WEEKDAYS[n.weekday()]}。", "待办:"]
    if tasks:
        for t in tasks:
            tag = "无时间" if t.due_at is None else (
                f"已过期{t.due_at:%m-%d}" if t.due_at < t0 else f"{t.due_at:%m-%d}")
            if (t.snooze_count or 0) >= 3:  # T27: 连延点名素材
                tag += f", 已延后{t.snooze_count}次"
            lines.append(f"- {t.title} ({tag})")
    else:
        lines.append("- (空)")
    # 近 48h 日程(T35): 今天+明天的时间事实, 早报/晚报能自然提起"明天是生日"
    if events:
        lines.append("日程(时间事实, 不是待办):")
        for e in events:
            when = "今天" if e.at < t0 + dt.timedelta(days=1) else "明天"
            when += f" {e.at:%H:%M}" if e.at.time() else ""
            cycle = {"weekly": "每周", "monthly": "每月", "yearly": "每年"}.get(e.recur, "")
            lines.append(f"- {e.title}({cycle}{when})" if cycle else f"- {e.title}({when})")
    lines.append("近期记忆:")
    if memories:
        lines.extend(f"- {m.content}" for m in memories)
    else:
        lines.append("- (空)")
    # 主动性素材(T5/T27): 意图复活 + 久违话题
    eng = memory if memory is not None else create_memory_backend(cfg, gw, sessionmaker)
    intentions = await eng.top_intentions(limit=2)
    if intentions:
        lines.append("用户反复提起的意向(想做的事):")
        lines.extend(f"- {m.content}(提过{m.mention_count}次)" for m in intentions)
    if cfg.proactivity.stale_days > 0:
        stale = await eng.stale(cfg.proactivity.stale_days, limit=3)
        if stale:
            lines.append("很久没提的话题(可自然回访一句):")
            lines.extend(f"- {m.content}" for m in stale)
    return "\n".join(lines)


async def ensure_inbox(sessionmaker) -> Session_:
    """定位(缺则建)「Echo 提醒」投递会话: kind=inbox, 只作落库记录,
    不以会话身份出现在会话列表里(T43)。手机投递(share.js)经
    GET /api/sessions/inbox 复用同一条, 提醒与手机分享落同一本账。"""
    async with sessionmaker() as s, s.begin():
        inbox = (await s.execute(
            select(Session_).where(Session_.kind == "inbox")
            .order_by(Session_.created_at).limit(1))).scalars().first()
        if inbox is None:
            inbox = Session_(id=new_id(), title=INBOX_TITLE, kind="inbox")
            s.add(inbox)
            await s.flush()
            s.expunge(inbox)   # 会话关闭后仍要把 id/title 读给调用方
        return inbox


async def _write_inbox(sessionmaker, reply: str, meta: dict) -> None:
    """主动消息永远落库到「Echo 提醒」会话(送达与否由预算门决定, 记录不丢)."""
    inbox = await ensure_inbox(sessionmaker)
    async with sessionmaker() as s, s.begin():
        s.add(Message(session_id=inbox.id, role="assistant", content=reply, meta=meta))
        await s.execute(
            update(Session_).where(Session_.id == inbox.id)
            .values(updated_at=now()))


async def _deliver(cfg: Config, hub, reply: str, *, name: str, level: str,
                   reason: str, title: str) -> None:
    """送达 = WS 广播(客户端弹原生通知/气泡) + 可选 ntfy/bark 转发 + Web Push 兜底(T21).
    T61: 每条渠道的投递结果进送达账本(失败亮设置红点), 失败经 change 广播让在线端立即刷新."""
    ev_type = "task_due" if name == "task_due" else "trigger"
    if hub is not None:
        await hub.broadcast({"type": ev_type, "name": name, "content": reply[:500],
                             "level": level, "reason": reason})
    failed = False
    if cfg.push.provider != "none":
        ok, hint = await send_push(cfg.push, title, reply[:200])
        record_delivery(cfg, "push", result="ok" if ok else "fail",
                        hint="" if ok else hint)
        failed = failed or not ok
    # T21 兜底: 没有任何在线客户端才走浏览器 Web Push——在线时 WS 已实时送达,
    # 再推系统通知就是双重打扰(与 ADR-009 同一哲学: 打扰要有预算)。
    online = hub.count if hub is not None else 0
    wp = getattr(cfg, "webpush", None)
    if wp is not None and wp.enabled and online == 0:
        from .webpush import send_web_push, store_for
        # 主动提醒落在「Echo 提醒」会话里, 而那是工作台的中间栏;
        # 用 #work 而不是裸 index.html —— 后者会按上次停留的视图落到 Today 首页, 点开通知看不到消息。
        sent, total = await send_web_push(cfg, store_for(cfg), title, reply[:200],
                                          url="/index.html#work")
        if total == 0:   # 还没订阅过任何浏览器: 是"未配置"不是故障, 不亮红点
            record_delivery(cfg, "webpush", result="none")
        else:
            ok = sent == total
            record_delivery(cfg, "webpush", result="ok" if ok else "fail",
                            hint="" if ok else f"{total - sent}/{total} 条投递失败(详情见后端日志)")
            failed = failed or not ok
    if failed and hub is not None:
        # 复用 change.kinds(零新增事件类型); 旧客户端 refreshChanged 对未知 kind 无分支即忽略
        await hub.broadcast({"type": "change", "kinds": ["push_status"]})


async def _fire(cfg: Config, gw: LLMGateway, sessionmaker, trig, memory=None) -> str | None:
    """执行 daily 触发器, 消息落库; 成功返回内容(送达由调用方过预算门), 失败返回 None."""
    try:
        if trig.style == "memory_reflection":
            # 睡眠时反思(Letta sleep-time compute): 整理记忆库而非打扰用户
            eng = memory if memory is not None else create_memory_backend(cfg, gw, sessionmaker)
            stats = await eng.reflect()
            if stats["added"] or stats["merged"] or stats["deactivated"] \
                    or stats.get("downgraded"):
                reply = ("我趁空闲整理了一下记忆: "
                         f"合并 {stats['merged']} 组重复、清理 {stats['deactivated']} 条过时、"
                         f"沉淀 {stats['added']} 条洞察。")
                if stats.get("downgraded"):
                    reply += (f"\n另外有 {stats['downgraded']} 个很久没提的想法我悄悄降了级——"
                              "它们都还在, 想做随时说一声。")
                if stats["insights"]:
                    reply += "\n" + "\n".join(f"· {i}" for i in stats["insights"][:3])
            else:
                reply = "(记忆库很整洁, 无需整理)"
        elif trig.style == "daily_plan":
            # T2: 生成今日计划, 优先级写回待办
            from .planner import generate_daily_plan
            plan = await generate_daily_plan(cfg, gw, sessionmaker)
            if plan["top"]:
                reply = "今日优先: " + " → ".join(plan["top"])
                if plan["note"]:
                    reply += f"。{plan['note']}"
            else:
                reply = plan["note"] or "(今日没有待办, 从容安排)"
        else:
            style_prompt = STYLES.get(trig.style) or (
                trig.prompt if trig.style == "custom" else STYLES["morning_brief"])
            ctx = await _build_context(cfg, gw, sessionmaker, memory)
            reply = await gw.complete(
                [{"role": "system",
                  "content": f"{cfg.persona.style}\n\n{style_prompt}\n直接输出给用户的内容, 不要情绪标签。"},
                 {"role": "user", "content": ctx}],
                temperature=0.6)
            reply = (reply or "").strip() or "(触发器激活, 但模型没有返回内容)"

        await _write_inbox(sessionmaker, reply, {"trigger": trig.name, "level": "p1",
                                                "reason": f"定时触发({trig.time} {trig.style})"})
        log.info("触发器已激活: %s", trig.name)
        return reply
    except Exception as e:  # noqa: BLE001
        log.warning("触发器 %s 执行失败: %s", trig.name, e)
        return None


# ---- 送达账本(T61): 渠道健康可见 --------------------------------------
# DELIVERY_KEY 定义在 _save_state 旁(108 行处); 这里只有它的四个读写函数。


def _delivery_path(cfg: Config) -> Path:
    return Path(cfg.storage.data_dir) / "triggers_state.json"


def load_delivery(cfg: Config) -> dict:
    """读送达账本: {channel: {result, at, hint, read}}; 无记录返回 {}."""
    return _load_state(_delivery_path(cfg)).get(DELIVERY_KEY, {})


def unread_delivery(cfg: Config) -> bool:
    """红点亮条件: 任一渠道 fail 且未被查看."""
    return any(isinstance(v, dict) and v.get("result") == "fail" and not v.get("read")
               for v in load_delivery(cfg).values())


def record_delivery(cfg: Config, channel: str, *, result: str,
                    hint: str = "", read: bool = False) -> None:
    """记一笔送达结果. load→改→save 全程无 await: 单事件循环内天然原子,
    与调度落账/设置页 ack 三个写者互不踩(各写各的段, 见 _save_state)."""
    path = _delivery_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)   # atomic_write_text 不建父目录(fsio.py)
    state = _load_state(path)
    rec = state.get(DELIVERY_KEY)
    if not isinstance(rec, dict):
        rec = {}
    rec[channel] = {"result": result, "at": f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}",
                    "hint": hint, "read": read}
    state[DELIVERY_KEY] = rec
    _save_state(path, state)


def ack_delivery(cfg: Config) -> None:
    """查看即已读: 全部渠道置 read=True(设置页通知区挂载时调用)."""
    path = _delivery_path(cfg)
    state = _load_state(path)
    rec = state.get(DELIVERY_KEY)
    if not isinstance(rec, dict):
        return
    for v in rec.values():
        if isinstance(v, dict):
            v["read"] = True
    _save_state(path, state)


OVERDUE_NAG_DAYS = dt.timedelta(days=2)  # 逾期(或延后期满)超过这么久的事不再每天点名, 留在待办的逾期列表里就够


async def scan_task_due(cfg: Config, gw: LLMGateway, sessionmaker,
                        state: dict, state_path: Path, hub, n: dt.datetime) -> None:
    """T4 到期扫描: 临期/逾期的 open 待办 → 一句人话提醒. 每条每天至多一次, 改期后重新武装."""
    if not gate(cfg, "p0"):  # 预算门在函数内再查一次: 调用方忘查也不越权(纯被动=零打扰)
        return
    ahead = dt.timedelta(minutes=cfg.proactivity.due_ahead_min)
    today = f"{n:%Y-%m-%d}"
    async with sessionmaker() as s:
        rows = list((await s.execute(
            select(Task).where(Task.status == "open", Task.due_at.is_not(None),
                               Task.due_at <= n + ahead,
                               # 已延后的待办在延后窗内免打扰, 到点恢复点名(与 context 注入的"延后至"一致)
                               or_(Task.snoozed_until.is_(None), Task.snoozed_until <= n))
            .order_by(Task.due_at).limit(10))).scalars().all())
    if not rows:
        return
    marks = state.get("task_due")
    if not isinstance(marks, dict):  # 账本结构异常时不假设可写
        marks = {}
    state["task_due"] = marks
    fired: list[tuple[Task, str]] = []
    for t in rows:
        # 拖了太多天的事不再每天点名: 起点取到期与延后期满里较晚的那个 ——
        # 用户明确"延后 3 天"的待办, 延后期满后仍有一段新的点名期
        since = max(t.due_at, t.snoozed_until) if t.snoozed_until else t.due_at
        if n - since > OVERDUE_NAG_DAYS:
            continue
        due_key = f"{t.due_at:%Y-%m-%d %H:%M}"
        rec = marks.get(t.id) if isinstance(marks.get(t.id), dict) else {}
        if rec.get("due") != due_key:  # 到期时间被改过 → 重新武装
            rec = {"due": due_key}
        # 预提醒只给"早就排好的事": 刚建出来 / 刚改过期的短期待办(说一句"两分钟后提醒我")
        # 不提前催, 到点再说。以前 13:14 说的话, 13:14:12 就被提醒"该起身去接杯水啦"
        settled = t.due_at - max(t.created_at, t.updated_at) > ahead
        if t.due_at < n:
            kind = "overdue"
        elif settled:
            kind = "approach"
        else:
            continue
        key = f"{kind}_date"
        if rec.get(key) == today:
            continue
        rec[key] = today
        marks[t.id] = rec
        fired.append((t, kind))
    if not fired:
        return
    # 先落账再发: 提醒类宁缺勿重(与 daily 触发器"先发后落账"相反, 生成失败当天不补发)
    _save_state(state_path, state)
    lines = []
    for t, kind in fired:
        if kind == "overdue":
            when = f"{t.due_at:%H:%M}" if t.due_at.date() == n.date() else f"{t.due_at:%m-%d %H:%M}"
            # 刚过点说"到点了", 拖久了才说"已过期": 晚十秒就"已过期"听着像在指责
            lines.append(f"- {t.title}({when} 到点了)" if n - t.due_at < dt.timedelta(minutes=15)
                         else f"- {t.title}(原定 {when}, 已过期)")
        else:
            mins = max(1, int((t.due_at - n).total_seconds() // 60))
            lines.append(f"- {t.title}({mins} 分钟后到期)")
    try:
        reply = await gw.complete(
            [{"role": "system",
              "content": f"{cfg.persona.style}\n\n以下待办到了时间节点。用 1-2 句自然的话提醒用户"
                         "(像贴身管家转述, 不要列表复述, 不说教)。直接输出提醒内容, 不要情绪标签。"},
             {"role": "user", "content": "\n".join(lines)}],
            temperature=0.6)
        reply = (reply or "").strip()
    except Exception as e:  # noqa: BLE001
        log.warning("到期提醒生成失败: %s", e)
        reply = ""
    if not reply:  # 兜底模板: LLM 不可用也绝不漏提醒(事务轨的生命线)
        verb = "快到时间了" if all(k == "approach" for _, k in fired) else "该处理了"
        reply = "提醒: " + "；".join(t.title for t, _ in fired) + f" {verb}。"
    reason = f"{len(fired)} 条待办临期/逾期: " + ", ".join(t.title[:20] for t, _ in fired)
    await _write_inbox(sessionmaker, reply,
                       {"trigger": "task_due", "level": "p0", "reason": reason,
                        "task_ids": [t.id for t, _ in fired]})
    await _deliver(cfg, hub, reply, name="task_due", level="p0", reason=reason,
                   title="Echo · 待办提醒")


async def scan_event_due(cfg: Config, gw: LLMGateway, sessionmaker,
                         state: dict, state_path: Path, hub, n: dt.datetime) -> None:
    """T35 时间事实提醒: 今天发生的事件(生日/例会/汇报)当天点名一次, 走 P0 预算门.

    周期事件过期后由 roll_recurring 推进下一次(at 变 → 账本键变, 自然重新武装);
    单次事件过了今天就不在窗口里, 不会反复打扰。
    """
    if not gate(cfg, "p0"):
        return
    await roll_recurring(sessionmaker)
    t0 = n.replace(hour=0, minute=0, second=0, microsecond=0)
    async with sessionmaker() as s:
        rows = list((await s.execute(
            select(Event).where(Event.at >= t0, Event.at < t0 + dt.timedelta(days=1))
            .order_by(Event.at).limit(10))).scalars().all())
    if not rows:
        return
    marks = state.get("event_due")
    if not isinstance(marks, dict):
        marks = {}
    state["event_due"] = marks
    today = f"{n:%Y-%m-%d}"
    fired: list[Event] = []
    for e in rows:
        at_key = f"{e.at:%Y-%m-%d %H:%M}"
        rec = marks.get(e.id) if isinstance(marks.get(e.id), dict) else {}
        if rec.get("at") != at_key:  # 周期滚动/被改期 → 重新武装
            rec = {"at": at_key}
        if rec.get("date") == today:
            continue
        rec["date"] = today
        marks[e.id] = rec
        fired.append(e)
    if not fired:
        return
    _save_state(state_path, state)  # 先落账再发: 提醒宁缺勿重(与 task_due 一致)
    lines = []
    for e in fired:
        when = f"{e.at:%H:%M}" if (e.at.hour or e.at.minute) else "今天"
        cycle = {"weekly": "每周", "monthly": "每月", "yearly": "每年"}.get(e.recur, "")
        lines.append(f"- {e.title}({cycle}{when})" if cycle else f"- {e.title}({when})")
    try:
        reply = await gw.complete(
            [{"role": "system",
              "content": f"{cfg.persona.style}\n\n以下是今天会发生的事(不是待办, 是时间事实)。"
                         "用 1-2 句自然的话提醒用户(像贴身管家报日程, 不说教)。"
                         "直接输出提醒内容, 不要情绪标签。"},
             {"role": "user", "content": "\n".join(lines)}],
            temperature=0.6)
        reply = (reply or "").strip()
    except Exception as e:  # noqa: BLE001
        log.warning("事件提醒生成失败: %s", e)
        reply = ""
    if not reply:  # 兜底模板: LLM 不可用也绝不漏提醒
        reply = "提醒: 今天有 " + "、".join(e.title for e in fired) + "。"
    reason = f"{len(fired)} 条今日事件: " + ", ".join(e.title[:20] for e in fired)
    await _write_inbox(sessionmaker, reply,
                       {"trigger": "event_due", "level": "p0", "reason": reason,
                        "event_ids": [e.id for e in fired]})
    await _deliver(cfg, hub, reply, name="event_due", level="p0", reason=reason,
                   title="Echo · 日程提醒")


REVIVAL_REPEAT_DAYS = 7  # 同一意图 N 天内不重复复活(T34, 防 P2 变复读机)


async def scan_intention_revival(cfg: Config, gw: LLMGateway, sessionmaker,
                                 state: dict, state_path: Path, hub, n: dt.datetime,
                                 memory=None) -> None:
    """T27 剩余 + T34: 意图复活 P2 消息——"很久以前你想做X, 还有兴趣吗?".

    材料的核心场景: 不是用户问它才答, 而是它知道什么时候该来找你。与 P1 简报里
    的轻提不同, 这是独立的软打扰, 受完整 P2 预算约束: 主动性等级≥4 + 每日限额 +
    冷却(p2_allow/p2_record), 同一意图 REVIVAL_REPEAT_DAYS 内不重复提起。
    失败即放弃(P2 是唠叨不是事务, 宁可不发, 不兜底不重试); 失败当天记一笔,
    避免网关不可用时每 30s 重试敲门。
    """
    if not gate(cfg, "p2") or not p2_allow(cfg, state, n):
        return
    if state.get("intention_revival_fail") == f"{n:%Y-%m-%d}":
        return  # 今天已失败过一次: 网关多半不可用, 别每 30s 敲一次门
    eng = memory if memory is not None else create_memory_backend(cfg, gw, sessionmaker)
    k_days = cfg.proactivity.stale_days or 14
    candidates = await eng.stale(k_days, limit=3, kind="intention")
    if not candidates:
        return
    ledger = state.get("intention_revival")  # {memory_id: 最近提起日期}
    if not isinstance(ledger, dict):
        ledger = {}  # 账本脏数据不拖垮复活扫描
    pick = None
    for m in candidates:
        last = ledger.get(m.id)
        if last:
            try:
                if n - dt.datetime.fromisoformat(last) < dt.timedelta(
                        days=REVIVAL_REPEAT_DAYS):
                    continue  # 最近刚提过它, 换下一位或沉默
            except ValueError:
                pass
        pick = m
        break
    if pick is None:
        return
    days_idle = max(1, (n - pick.updated_at).days)
    try:
        reply = await gw.complete(
            [{"role": "system",
              "content": f"{cfg.persona.style}\n\n用户很久以前表达过一个想法, 一直没下文。"
                         f"用 1-2 句自然地问用户现在还有没有兴趣, 语气轻, 不催促不指责, "
                         f"给台阶(比如'先放着也没关系, 就随口一问')。"
                         f"直接输出消息内容, 不要情绪标签。"},
             {"role": "user",
              "content": f"想法: {pick.content}\n提过{pick.mention_count}次, "
                         f"首次约{pick.created_at:%Y-%m-%d}, 已{days_idle}天没再提起"}],
            temperature=0.6)
        reply = (reply or "").strip()
    except Exception as e:  # noqa: BLE001
        log.warning("意图复活消息生成失败: %s", e)
        reply = ""
    if not reply:
        state["intention_revival_fail"] = f"{n:%Y-%m-%d}"  # 失败记账: 今天不再重试
        _save_state(state_path, state)
        return
    p2_record(state, state_path, n)
    state.pop("intention_revival_fail", None)  # 成功即清失败标记
    ledger[pick.id] = f"{n:%Y-%m-%d}"
    # 清理久远账目(超过 4 个静默期的记录不再有用途)
    horizon = dt.timedelta(days=REVIVAL_REPEAT_DAYS * 4)
    for k, v in list(ledger.items()):
        if not isinstance(v, str):
            continue
        try:
            if n - dt.datetime.fromisoformat(v) > horizon:
                ledger.pop(k)
        except ValueError:
            ledger.pop(k, None)
    state["intention_revival"] = ledger
    _save_state(state_path, state)
    reason = (f"意图复活: {pick.content[:30]}(提过{pick.mention_count}次, "
              f"已{days_idle}天未提)")
    await _write_inbox(sessionmaker, reply,
                       {"trigger": "intention_revival", "level": "p2", "reason": reason,
                        "memory_id": pick.id})
    await _deliver(cfg, hub, reply, name="intention_revival", level="p2", reason=reason,
                   title="Echo · 想起一件事")


async def _prune_ledger(sessionmaker, state: dict) -> None:
    """清掉已完成/已删除的待办与事件的到期账目(每次提醒都有键, 不清则无界增长)."""
    async with sessionmaker() as s:
        task_ids = set((await s.execute(select(Task.id))).scalars())
        event_ids = set((await s.execute(select(Event.id))).scalars())
    for key, alive in (("task_due", task_ids), ("event_due", event_ids)):
        marks = state.get(key)
        if not isinstance(marks, dict):
            continue
        for k in [k for k in marks if k not in alive]:
            marks.pop(k)


RETRY_AFTER = dt.timedelta(minutes=10)  # 失败退避, 避免整天每 30s 重试刷日志


async def scheduler_loop(cfg: Config, gw: LLMGateway, sessionmaker, data_dir: Path,
                         hub=None, memory=None) -> None:
    state_path = data_dir / "triggers_state.json"
    state = _load_state(state_path)
    # 记忆后端只构建一次(向量缓存/语义库都贵), 各扫描共用
    memory = memory if memory is not None else create_memory_backend(cfg, gw, sessionmaker)
    next_retry: dict[str, dt.datetime] = {}  # 失败退避(仅内存, 重启后当天可再试一次)
    log.info("触发器循环启动, 启用数: %d, 主动性等级: %d",
             sum(1 for t in cfg.triggers if t.enabled), cfg.proactivity.level)
    while True:
        try:
            n = dt.datetime.now()
            today = f"{n:%Y-%m-%d}"
            if state.get("ledger_pruned") != today:  # 每天一次: 清理已消失实体的到期账目
                await _prune_ledger(sessionmaker, state)
                state["ledger_pruned"] = today
                _save_state(state_path, state)
            if gate(cfg, "p0"):
                await scan_task_due(cfg, gw, sessionmaker, state, state_path, hub, n)
                await scan_event_due(cfg, gw, sessionmaker, state, state_path, hub, n)
            if gate(cfg, "p2"):  # P2 内部再过 p2_allow(每日限额+冷却), 30s 一查成本可忽略
                await scan_intention_revival(cfg, gw, sessionmaker, state, state_path,
                                             hub, n, memory)
            for trig in cfg.triggers:
                if not trig.enabled or trig.type != "daily":
                    continue
                try:
                    hh, mm = (int(x) for x in trig.time.split(":")[:2])
                except ValueError:
                    continue
                due_now = (n.hour, n.minute) >= (hh, mm)
                dkey = f"daily:{trig.name}"  # 命名空间隔离: name 撞上保留键(p2 等)也不互相污染
                if not due_now or state.get(dkey) == today:
                    continue
                if next_retry.get(trig.name, dt.datetime.min) > n:
                    continue
                # 先执行后落状态: 失败则保留当天重试机会
                reply = await _fire(cfg, gw, sessionmaker, trig, memory)
                if reply is not None:
                    state[dkey] = today
                    _save_state(state_path, state)
                    next_retry.pop(trig.name, None)
                    # 记忆反思是后台整理不属打扰; 其余触发器过 P1 预算门再送达
                    if trig.style != "memory_reflection" and gate(cfg, "p1"):
                        await _deliver(cfg, hub, reply, name=trig.name, level="p1",
                                       reason=f"定时触发({trig.time} {trig.style})",
                                       title=f"Echo · {trig.name}")
                else:
                    next_retry[trig.name] = n + RETRY_AFTER
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("调度循环异常: %s", e)
        await asyncio.sleep(30)
