"""触发器: 到点由 Echo 主动组装上下文生成消息, 写入提醒会话并推送."""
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
    ),
    "evening_review": (
        "现在是晚上。根据用户的待办和记忆, 用 2-4 句话做轻松的晚间复盘: "
        "今天完成了什么(如有)、明天最重要的一两件事、一句放松的晚安。不制造焦虑。"
    ),
}


def _load_state(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _save_state(path: Path, state: dict) -> None:
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


async def _build_context(cfg: Config, sessionmaker) -> str:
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
            lines.append(f"- {t.title} ({tag})")
    else:
        lines.append("- (空)")
    lines.append("近期记忆:")
    if memories:
        lines.extend(f"- {m.content}" for m in memories)
    else:
        lines.append("- (空)")
    return "\n".join(lines)


async def _fire(cfg: Config, gw: LLMGateway, sessionmaker, trig) -> str | None:
    """执行触发器, 成功返回生成的消息内容(用于 WS 广播), 失败返回 None."""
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
        else:
            style_prompt = STYLES.get(trig.style) or (
                trig.prompt if trig.style == "custom" else STYLES["morning_brief"])
            ctx = await _build_context(cfg, sessionmaker)
            reply = await gw.complete(
                [{"role": "system",
                  "content": f"{cfg.persona.style}\n\n{style_prompt}\n直接输出给用户的内容, 不要情绪标签。"},
                 {"role": "user", "content": ctx}],
                temperature=0.6)
            reply = (reply or "").strip() or "(触发器激活, 但模型没有返回内容)"

        async with sessionmaker() as s, s.begin():
            inbox = (await s.execute(
                select(Session_).where(Session_.title == INBOX_TITLE)
                .order_by(Session_.created_at).limit(1))).scalars().first()
            if inbox is None:
                inbox = Session_(id=new_id(), title=INBOX_TITLE)
                s.add(inbox)
                await s.flush()
            s.add(Message(session_id=inbox.id, role="assistant", content=reply,
                          meta={"trigger": trig.name}))
            inbox.updated_at = now()

        if cfg.push.provider != "none":
            await send_push(cfg.push, f"Echo · {trig.name}", reply[:200])
        log.info("触发器已激活: %s", trig.name)
        return reply
    except Exception as e:  # noqa: BLE001
        log.warning("触发器 %s 执行失败: %s", trig.name, e)
        return None


RETRY_AFTER = dt.timedelta(minutes=10)  # 失败退避, 避免整天每 30s 重试刷日志


async def scheduler_loop(cfg: Config, gw: LLMGateway, sessionmaker, data_dir: Path,
                         hub=None) -> None:
    state_path = data_dir / "triggers_state.json"
    state = _load_state(state_path)
    next_retry: dict[str, dt.datetime] = {}  # 失败退避(仅内存, 重启后当天可再试一次)
    log.info("触发器循环启动, 启用数: %d",
             sum(1 for t in cfg.triggers if t.enabled))
    while True:
        try:
            n = dt.datetime.now()
            today = f"{n:%Y-%m-%d}"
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
                    if hub is not None and trig.style != "memory_reflection":
                        await hub.broadcast({"type": "trigger", "name": trig.name,
                                             "content": reply[:500]})
                else:
                    next_retry[trig.name] = n + RETRY_AFTER
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("调度循环异常: %s", e)
        await asyncio.sleep(30)
