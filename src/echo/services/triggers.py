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

from sqlalchemy import select

from ..agent import WEEKDAYS
from ..config import Config
from ..db import Memory, Message, Session_, Task, new_id, now
from ..llm import LLMGateway
from .push import send_push

log = logging.getLogger("echo.scheduler")

INBOX_TITLE = "Echo 提醒"

STYLES = {
    "morning_brief": (
        "现在是早晨。根据用户的待办和记忆, 用 2-4 句话给用户一份简短早安简报: "
        "今天/近期有什么要做的、有没有被搁置很久的事、一句轻松的问候。像贴身管家, 简洁不说教。"
        "上下文里若有「反复提起的意向」「很久没提的话题」「已延后多次的待办」, 挑最值得的一两条自然带一句, "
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
    """预算门: 是否允许送达(广播/推送). 1 视同 2(仅 P0)."""
    return cfg.proactivity.level >= MIN_LEVEL.get(level, 99)


def p2_allow(cfg: Config, state: dict, n: dt.datetime) -> bool:
    """P2 软打扰限额: 当日条数上限(level4=1条, level5=2条) + 冷却间隔."""
    rec = state.get("p2") or {}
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
    rec = state.get("p2") or {}
    if rec.get("date") != f"{n:%Y-%m-%d}":
        rec = {"date": f"{n:%Y-%m-%d}", "count": 0}
    rec["count"] = rec.get("count", 0) + 1
    rec["last"] = n.isoformat()
    state["p2"] = rec
    _save_state(state_path, state)


def _load_state(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _save_state(path: Path, state: dict) -> None:
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


async def _build_context(cfg: Config, gw: LLMGateway, sessionmaker) -> str:
    t0 = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    async with sessionmaker() as s:
        tasks = list((await s.execute(
            select(Task).where(Task.status == "open")
            .order_by(Task.due_at.is_(None), Task.due_at).limit(15)
        )).scalars().all())
        memories = list((await s.execute(
            select(Memory).where(Memory.active)
            .order_by(Memory.updated_at.desc()).limit(8)
        )).scalars().all())
    n = dt.datetime.now()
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
    lines.append("近期记忆:")
    if memories:
        lines.extend(f"- {m.content}" for m in memories)
    else:
        lines.append("- (空)")
    # 主动性素材(T5/T27): 意图复活 + 久违话题
    from ..memory import MemoryEngine
    eng = MemoryEngine(cfg, gw, sessionmaker)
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


async def _write_inbox(sessionmaker, reply: str, meta: dict) -> None:
    """主动消息永远落库到「Echo 提醒」会话(送达与否由预算门决定, 记录不丢)."""
    async with sessionmaker() as s, s.begin():
        inbox = (await s.execute(
            select(Session_).where(Session_.title == INBOX_TITLE)
            .order_by(Session_.created_at).limit(1))).scalars().first()
        if inbox is None:
            inbox = Session_(id=new_id(), title=INBOX_TITLE)
            s.add(inbox)
            await s.flush()
        s.add(Message(session_id=inbox.id, role="assistant", content=reply, meta=meta))
        inbox.updated_at = now()


async def _deliver(cfg: Config, hub, reply: str, *, name: str, level: str,
                   reason: str, title: str) -> None:
    """送达 = WS 广播(客户端弹原生通知/气泡) + 可选 ntfy/bark 转发."""
    ev_type = "task_due" if name == "task_due" else "trigger"
    if hub is not None:
        await hub.broadcast({"type": ev_type, "name": name, "content": reply[:500],
                             "level": level, "reason": reason})
    if cfg.push.provider != "none":
        await send_push(cfg.push, title, reply[:200])


async def _fire(cfg: Config, gw: LLMGateway, sessionmaker, trig) -> str | None:
    """执行 daily 触发器, 消息落库; 成功返回内容(送达由调用方过预算门), 失败返回 None."""
    try:
        if trig.style == "memory_reflection":
            # 睡眠时反思(Letta sleep-time compute): 整理记忆库而非打扰用户
            from ..memory import MemoryEngine
            eng = MemoryEngine(cfg, gw, sessionmaker)
            stats = await eng.reflect()
            if stats["added"] or stats["merged"] or stats["deactivated"]:
                reply = ("我趁空闲整理了一下记忆: "
                         f"合并 {stats['merged']} 组重复、清理 {stats['deactivated']} 条过时、"
                         f"沉淀 {stats['added']} 条洞察。")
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
            ctx = await _build_context(cfg, gw, sessionmaker)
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
                               Task.due_at <= n + ahead)
            .order_by(Task.due_at).limit(10))).scalars().all())
    if not rows:
        return
    marks = state.setdefault("task_due", {})
    fired: list[tuple[Task, str]] = []
    for t in rows:
        due_key = f"{t.due_at:%Y-%m-%d %H:%M}"
        rec = marks.get(t.id) if isinstance(marks.get(t.id), dict) else {}
        if rec.get("due") != due_key:  # 到期时间被改过 → 重新武装
            rec = {"due": due_key}
        kind = "overdue" if t.due_at < n else "approach"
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
            lines.append(f"- {t.title}(原定 {t.due_at:%m-%d %H:%M}, 已过期)")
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


RETRY_AFTER = dt.timedelta(minutes=10)  # 失败退避, 避免整天每 30s 重试刷日志


async def scheduler_loop(cfg: Config, gw: LLMGateway, sessionmaker, data_dir: Path,
                         hub=None) -> None:
    state_path = data_dir / "triggers_state.json"
    state = _load_state(state_path)
    next_retry: dict[str, dt.datetime] = {}  # 失败退避(仅内存, 重启后当天可再试一次)
    log.info("触发器循环启动, 启用数: %d, 主动性等级: %d",
             sum(1 for t in cfg.triggers if t.enabled), cfg.proactivity.level)
    while True:
        try:
            n = dt.datetime.now()
            today = f"{n:%Y-%m-%d}"
            if gate(cfg, "p0"):
                await scan_task_due(cfg, gw, sessionmaker, state, state_path, hub, n)
            for trig in cfg.triggers:
                if not trig.enabled or trig.type != "daily":
                    continue
                try:
                    hh, mm = (int(x) for x in trig.time.split(":")[:2])
                except ValueError:
                    continue
                due_now = (n.hour, n.minute) >= (hh, mm)
                if not due_now or state.get(trig.name) == today:
                    continue
                if next_retry.get(trig.name, dt.datetime.min) > n:
                    continue
                # 先执行后落状态: 失败则保留当天重试机会
                reply = await _fire(cfg, gw, sessionmaker, trig)
                if reply is not None:
                    state[trig.name] = today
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
