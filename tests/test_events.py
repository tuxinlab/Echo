"""事件(时间事实)测试: 周期推进 / CRUD / 当天扫描 / Today 段 / 聊天工具."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from conftest import FakeGateway, make_test_cfg
from echo.agent.tools import ToolRegistry
from echo.api import create_app
from echo.api import state as api_state
from echo.db import Event, Message
from echo.memory import MemoryEngine
from echo.services.events import EventService, next_occurrence, roll_recurring
from echo.services.triggers import _build_context, scan_event_due


async def _inbox_events(db) -> int:
    async with db() as s:
        rows = list((await s.execute(
            select(Message).where(Message.role == "assistant"))).scalars().all())
    return sum(1 for m in rows if (m.meta or {}).get("trigger") == "event_due")


# ---- 周期推进 ----------------------------------------------------------

def test_next_occurrence_weekly():
    at = dt.datetime(2026, 9, 10, 9, 0)  # 周四
    ref = dt.datetime(2026, 9, 15, 10, 0)
    assert next_occurrence(at, "weekly", ref) == dt.datetime(2026, 9, 17, 9, 0)


def test_next_occurrence_monthly_clamps_to_month_end():
    assert next_occurrence(dt.datetime(2026, 1, 31, 9, 0), "monthly",
                           dt.datetime(2026, 2, 15)) == dt.datetime(2026, 2, 28, 9, 0)
    # 2月28日之后下个月回到31日(3月有31天)
    assert next_occurrence(dt.datetime(2026, 2, 28, 9, 0), "monthly",
                           dt.datetime(2026, 3, 1)) == dt.datetime(2026, 3, 28, 9, 0)


def test_next_occurrence_yearly_and_single():
    # 2025-09-10 按年滚动, ref=2026-09-17 → 下一次是 2027-09-10
    assert next_occurrence(dt.datetime(2025, 9, 10, 0, 0), "yearly",
                           dt.datetime(2026, 9, 17)) == dt.datetime(2027, 9, 10, 0, 0)
    # 未知周期视作单次, 原样返回
    past = dt.datetime(2020, 1, 1, 8, 0)
    assert next_occurrence(past, "", dt.datetime(2026, 9, 17)) == past
    assert next_occurrence(past, "daily", dt.datetime(2026, 9, 17)) == past


async def test_roll_recurring_only_rolls_before_today(db):
    svc = EventService(db)
    n = dt.datetime.now()
    await svc.create("每周例会", n - dt.timedelta(days=8), recur="weekly")
    evt = await svc.create("今天的事", n + dt.timedelta(hours=1))
    # 把"今天的事"的 at 压到今天已过去的时刻 → 仍不应被滚动(当天还要点名)
    past_today = n.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(hours=1)
    async with db() as s, s.begin():
        obj = await s.get(Event, evt.id)
        obj.at = past_today
    rolled = await roll_recurring(db)
    assert rolled == 1  # 只滚了上周的例会
    rows = await svc.list(include_past=True)
    by_title = {r.title: r.at for r in rows}
    assert by_title["每周例会"] > n
    assert by_title["今天的事"] == past_today


# ---- CRUD 路由 ---------------------------------------------------------

@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg = make_test_cfg(tmp_path)
    fake = FakeGateway(cfg)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: fake)
    app = create_app(cfg)
    with TestClient(app) as c:
        yield c, fake


def test_event_crud_routes(client):
    c, _ = client
    r = c.post("/api/events", json={"title": "朋友生日", "at": "2026-10-01", "recur": "yearly"})
    assert r.status_code == 200
    eid = r.json()["id"]
    assert r.json()["recur"] == "yearly"
    assert c.get("/api/events").json()[0]["title"] == "朋友生日"
    r = c.patch(f"/api/events/{eid}", json={"at": "2026-10-02 14:00", "recur": ""})
    assert r.json()["at"].startswith("2026-10-02T14:00")
    assert c.delete(f"/api/events/{eid}").json()["ok"] is True
    assert c.get("/api/events").json() == []
    assert c.post("/api/events", json={"title": "坏时间", "at": "10月1号"}).status_code == 422


# ---- 当天扫描(T35, 走 P0 预算门) ----------------------------------------

@pytest.fixture
def trig_env(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    return cfg, gw, db, {}, tmp_path / "st.json"


async def test_scan_event_due_fires_once_then_rearms(trig_env):
    cfg, gw, db, state, state_path = trig_env
    svc = EventService(db)
    n = dt.datetime.now()
    today0 = n.replace(hour=0, minute=0, second=0, microsecond=0)
    await svc.create("项目汇报", today0 + dt.timedelta(hours=20))
    weekly = await svc.create("每周例会", today0 + dt.timedelta(days=7), recur="weekly")
    await scan_event_due(cfg, gw, db, state, state_path, None, n)
    assert await _inbox_events(db) == 1  # 未来7天外的例会不响, 今天的事件响
    await scan_event_due(cfg, gw, db, state, state_path, None, n)
    assert await _inbox_events(db) == 1  # 同一天不重发
    # 时间推进到明天: 单次事件不再响(昨天已过窗口), 手动把例会滚到今天 → 重新武装
    await scan_event_due(cfg, gw, db, state, state_path, None, n + dt.timedelta(days=1))
    assert await _inbox_events(db) == 1
    async with db() as s, s.begin():
        obj = await s.get(Event, weekly.id)
        obj.at = (n + dt.timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    await scan_event_due(cfg, gw, db, state, state_path, None, n + dt.timedelta(days=1))
    assert await _inbox_events(db) == 2


async def test_scan_event_due_gate_blocks(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    cfg.proactivity.level = 0
    today0 = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    await EventService(db).create("生日", today0 + dt.timedelta(hours=3))
    await scan_event_due(cfg, FakeGateway(cfg), db, {}, tmp_path / "st.json", None,
                         dt.datetime.now())
    assert await _inbox_events(db) == 0


# ---- Today 段 + 聊天工具 ------------------------------------------------

async def test_today_includes_events(client):
    c, _ = client
    today0 = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    c.post("/api/events", json={"title": "今晚运动", "at": (today0 + dt.timedelta(hours=19)).isoformat()})
    c.post("/api/events", json={"title": "下个月装修", "at": (today0 + dt.timedelta(days=30)).isoformat()})
    data = c.get("/api/today").json()
    titles = [e["title"] for e in data.get("events", [])]
    assert titles == ["今晚运动"]  # 7 天窗口外的不进 Today


async def test_event_chat_tools(db):
    reg = ToolRegistry(None, db)
    r = await reg.execute("add_event", {"title": "周五提交报告",
                                        "at": "2026-10-09", "recur": "weekly"})
    assert r["ok"] is True
    r = await reg.execute("list_events", {})
    assert r["ok"] is True and len(r["events"]) == 1
    r = await reg.execute("delete_event", {"id": r["events"][0]["id"]})
    assert r["ok"] is True
    assert await EventService(db).list(include_past=True) == []


# ---- 早报上下文(T35 联动): 日程进简报, 翻篇记忆不进 ----------------------

async def test_brief_context_includes_events_and_skips_closed(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    t0 = dt.datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    await EventService(db).create("朋友生日", t0 + dt.timedelta(hours=10), recur="yearly")
    await EventService(db).create("项目汇报", t0 + dt.timedelta(days=1, hours=3))
    closed = await eng.add("用户喜欢晚上工作", "profile")
    await eng.supersede(closed, "用户现在喜欢早上工作")
    ctx = await _build_context(cfg, gw, db)
    assert "日程" in ctx
    assert "朋友生日" in ctx and "今天" in ctx
    assert "项目汇报" in ctx and "明天" in ctx
    assert "晚上工作" not in ctx          # 已翻篇记忆退出简报上下文
    assert "早上工作" in ctx              # 取代后的现行记忆照常注入


async def test_brief_context_reuses_injected_memory(tmp_path, db):
    """调度循环与路由共用同一后端实例: 每轮重建引擎会让向量缓存永远冷启."""
    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    seen: list[str] = []

    class SpyMemory:
        async def top_intentions(self, limit=2, min_mentions=2):
            seen.append("intentions")
            return []

        async def stale(self, k_days, limit=3, kind=None):
            seen.append("stale")
            return []

    await _build_context(cfg, gw, db, SpyMemory())
    assert seen == ["intentions", "stale"]
