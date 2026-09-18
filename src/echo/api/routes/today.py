"""Today 聚合路由(T29): 今日面板的五段式数据源, 一屏回答"我现在该看什么".

🔥今天(到期+逾期) / 💭最近在想(高提及意图) / 📥未处理素材(episode) /
🕰很久以前你想做(休眠意图) / 🤖我想提醒你(AI 日计划 T2 + 连延待办点名)。
POST /today/plan: AI 生成今日优先级并写回(T2)。
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from ...db import Memory, Task
from ..deps import get_state
from ..state import AppState

router = APIRouter()

NUDGE_THRESHOLD = 3  # 连延 N 次以上进入"我想提醒你"


def _load_plan(cfg) -> dict | None:
    """当天最新 AI 日计划(planner.save_plan 落盘); 隔日/缺失/损坏返回 None."""
    try:
        data = json.loads((Path(cfg.storage.data_dir) / "plan.json").read_text(encoding="utf-8"))
        return data if data.get("date") == f"{dt.datetime.now():%Y-%m-%d}" else None
    except (OSError, json.JSONDecodeError):
        return None


def _task_dict(t: Task) -> dict:
    return {"id": t.id, "title": t.title,
            "due_at": t.due_at.isoformat() if t.due_at else None,
            "snooze_count": t.snooze_count or 0, "priority": t.priority}


@router.get("/today")
async def get_today(st: AppState = Depends(get_state)):
    now = dt.datetime.now()
    t0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
    async with st.sm() as s:
        today_rows = list((await s.execute(
            select(Task).where(Task.status == "open", Task.due_at.is_not(None),
                               Task.due_at < t0 + dt.timedelta(days=1))
            .order_by(Task.due_at).limit(20))).scalars().all())
        nudge_row = (await s.execute(
            select(Task).where(Task.status == "open", Task.snooze_count >= NUDGE_THRESHOLD)
            .order_by(Task.snooze_count.desc(), Task.updated_at.desc()).limit(1)
        )).scalars().first()
        episode_count = (await s.execute(
            select(func.count()).select_from(Memory)
            .where(Memory.active, Memory.valid_until.is_(None),
                   Memory.kind == "episode"))).scalar() or 0
        episodes = list((await s.execute(
            select(Memory).where(Memory.active, Memory.valid_until.is_(None),
                                 Memory.kind == "episode")
            .order_by(Memory.created_at.desc()).limit(5))).scalars().all())
    eng = st.memory
    intentions = await eng.top_intentions(limit=3, min_mentions=2)
    k_days = st.cfg.proactivity.stale_days or 14
    longago = await eng.stale(k_days, limit=3, kind="intention")
    # 近 7 天日程(T35): 时间事实与待办分轨, 但同屏呈现
    from ...services.events import EventService, roll_recurring
    await roll_recurring(st.sm)
    events = await EventService(st.sm).upcoming(days=7, limit=5)

    def mem_dict(m: Memory) -> dict:
        return {"id": m.id,  # 完整 id: Today 意图卡按钮要调 shelve/revive(T34)
                "content": m.content,
                "mention_count": m.mention_count or 1,
                "shelve_count": getattr(m, "shelve_count", 0) or 0,
                "status": getattr(m, "status", "") or "",
                "updated_at": m.updated_at.isoformat()}

    def event_dict(e) -> dict:
        return {"id": e.id, "title": e.title,
                "at": e.at.isoformat() if e.at else None, "recur": e.recur or ""}

    return {
        "date": f"{now:%Y-%m-%d}",
        "today_tasks": [_task_dict(t) for t in today_rows],
        "events": [event_dict(e) for e in events],
        "intentions": [mem_dict(m) for m in intentions],
        "inbox": [mem_dict(m) for m in episodes],
        "inbox_count": int(episode_count),
        "longago": [mem_dict(m) for m in longago],
        "plan": _load_plan(st.cfg),  # T2: 当天 AI 日计划(🤖 段置顶)
        "nudge": _task_dict(nudge_row) if nudge_row else None,
    }


@router.post("/today/plan")
async def post_plan(st: AppState = Depends(get_state)):
    """T2: AI 生成今日计划, 优先级写回待办."""
    from ...services.planner import generate_daily_plan
    result = await generate_daily_plan(st.cfg, st.gw, st.sm)
    return {"ok": True, **result}
