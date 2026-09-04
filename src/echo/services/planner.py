"""每日计划生成(T2): 当天待办+近期关注 → LLM 排优先级写回 + 一句话计划.

priority 语义沿用 db 约定: 1=今天必须 2=本周内 3=可以缓。
LLM 返回的 id 必须在候选集内才写回(T13 教训: 不信模型编造的 id)。
"""
from __future__ import annotations

import datetime as dt
import json
import re

from sqlalchemy import select

from ..config import Config
from ..db import Memory, Task
from ..llm import LLMGateway
from .tasks import TaskService

PLAN_SYSTEM = """你是任务规划器。根据截止时间与用户近期关注, 给每条待办标优先级\
(1=今天必须做, 2=本周内做, 3=可以缓), 并选出今天最重要的至多 3 件(top)。
只输出 JSON(无其他文字):
{"top": ["待办id"], "priorities": [{"id": "待办id", "priority": 1}], "note": "一句话给用户的安排建议"}"""


def _parse_json_obj(raw: str) -> dict:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw).strip()
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


async def generate_daily_plan(cfg: Config, gw: LLMGateway, sessionmaker) -> dict:
    """生成今日计划: 写回优先级, 返回 {"planned", "top", "note"} 供面板/触发器展示."""
    t0 = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    async with sessionmaker() as s:
        tasks = list((await s.execute(
            select(Task).where(Task.status == "open")
            .order_by(Task.due_at.is_(None), Task.due_at).limit(15)
        )).scalars().all())
        intentions = list((await s.execute(
            select(Memory).where(Memory.active, Memory.kind == "intention")
            .order_by(Memory.mention_count.desc()).limit(3))).scalars().all())
    if not tasks:
        return {"planned": 0, "top": [], "note": "今天没有待办, 想到什么随时丢给我"}
    lines = []
    for t in tasks:
        due = "无时间" if t.due_at is None else (
            f"已过期{t.due_at:%m-%d}" if t.due_at < t0 else f"{t.due_at:%m-%d}")
        lines.append(f"- id={t.id} [{t.priority}] {t.title} ({due})")
    ctx = "\n".join(lines)
    if intentions:
        ctx += "\n用户近期反复关注的意向: " + "；".join(m.content for m in intentions)
    svc = TaskService(sessionmaker)
    try:
        raw = await gw.complete(
            [{"role": "system", "content": PLAN_SYSTEM},
             {"role": "user", "content": ctx}],
            temperature=0.3)
        plan = _parse_json_obj(raw)
    except Exception:  # noqa: BLE001
        plan = {}
    by_id = {t.id: t for t in tasks}
    applied = 0
    for item in (plan.get("priorities") or [])[:20]:
        if not isinstance(item, dict):
            continue
        t = by_id.get(str(item.get("id", "")))  # 须为完整 id 且在候选集内(T13)
        try:
            prio = int(item.get("priority", 2))
        except (TypeError, ValueError):
            continue
        if t is not None and prio in (1, 2, 3) and prio != t.priority:
            await svc.update(t.id, priority=prio)
            applied += 1
    top = [by_id[i].title for i in (plan.get("top") or [])[:3] if i in by_id]
    note = str(plan.get("note") or "").strip()
    return {"planned": applied, "top": top, "note": note}
