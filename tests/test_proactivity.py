"""主动性测试(ADR-009): 打扰预算门 / P2 限额 / 到期扫描 / 久违话题 / 意图提及 / 延后计数."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from conftest import FakeGateway, make_test_cfg
from echo.api import create_app
from echo.api import state as api_state
from echo.config import Config
from echo.db import Memory
from echo.memory import MemoryEngine
from echo.services.tasks import TaskService, is_postponed, resolve_snooze_preset
from echo.services.triggers import (
    gate,
    p2_allow,
    p2_record,
    scan_task_due,
)


async def _inbox_count(db, trigger="task_due") -> int:
    """「Echo 提醒」会话里 trigger 类型的主动消息条数(内存过滤, 避免 JSON LIKE 转义坑)."""
    from echo.db import Message
    async with db() as s:
        rows = list((await s.execute(select(Message).where(Message.role == "assistant"))).scalars().all())
    return sum(1 for m in rows if (m.meta or {}).get("trigger") == trigger)


# ---- 预算门(T28) ------------------------------------------------------

def test_gate_thresholds(tmp_path):
    cfg = make_test_cfg(tmp_path)
    for level, p0, p1, p2 in [(0, False, False, False), (1, True, False, False),
                              (2, True, False, False),
                              (3, True, True, False), (4, True, True, True),
                              (5, True, True, True)]:
        cfg.proactivity.level = level
        assert gate(cfg, "p0") is p0, f"level={level} 的 P0 判定不符"
        assert gate(cfg, "p1") is p1, f"level={level} 的 P1 判定不符"
        assert gate(cfg, "p2") is p2, f"level={level} 的 P2 判定不符"


def test_gate_level_one_means_p0_only(tmp_path):
    """config/ProactivityCfg 的文案承诺"1 视同 2": 手改 YAML 成 1 不该连到期提醒都发不出."""
    cfg = make_test_cfg(tmp_path)
    cfg.proactivity.level = 1
    assert gate(cfg, "p0") is True
    assert gate(cfg, "p1") is False
    assert gate(cfg, "p2") is False


def test_p2_daily_limit_and_cooldown(tmp_path):
    cfg = make_test_cfg(tmp_path)
    cfg.proactivity.level = 4
    cfg.proactivity.p2_cooldown_hours = 4
    now = dt.datetime(2026, 9, 4, 10, 0)
    state: dict = {}
    assert p2_allow(cfg, state, now)
    p2_record(state, tmp_path / "st.json", now)  # 第一笔: 记账+落盘
    # level4 当日限额 1 条: 冷却期内/外都拒绝
    assert not p2_allow(cfg, state, now + dt.timedelta(minutes=30))
    later = now + dt.timedelta(hours=5)
    assert not p2_allow(cfg, state, later)
    # level5 限额放宽到 2 → 过冷却允许第二条; 但冷却期内仍拒绝
    cfg.proactivity.level = 5
    state["p2"]["count"] = 1
    assert not p2_allow(cfg, state, now + dt.timedelta(minutes=30))
    assert p2_allow(cfg, state, later)
    state["p2"]["count"] = 2
    assert not p2_allow(cfg, state, later)
    # 跨天重置
    assert p2_allow(cfg, state, now + dt.timedelta(days=1))


# ---- 到期扫描(T4) -----------------------------------------------------

@pytest.fixture
def trig_env(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    state: dict = {}
    state_path = tmp_path / "st.json"
    return cfg, gw, db, state, state_path


async def test_scan_task_due_fires_once_per_day(trig_env):
    cfg, gw, db, state, state_path = trig_env
    svc = TaskService(db)
    n = dt.datetime.now()
    # 建出来时离到期 40 分钟(超过 30 分钟的预提醒窗口): 12 分钟后它进窗口, 算"早就排好的事"
    await svc.create("交报告", due_at=n + dt.timedelta(minutes=40))    # 临期
    await svc.create("昨天该做的事", due_at=n - dt.timedelta(days=1))  # 逾期
    await svc.create("下周的事", due_at=n + dt.timedelta(days=7))      # 窗口外
    await svc.create("没时间的闲事")                                    # 无到期
    at = n + dt.timedelta(minutes=12)
    await scan_task_due(cfg, gw, db, state, state_path, None, at)
    assert await _inbox_count(db) == 1  # 两条命中合并成一条提醒
    # 同一天再扫: 不重发
    await scan_task_due(cfg, gw, db, state, state_path, None, at)
    assert await _inbox_count(db) == 1
    # 账本已落盘
    assert state["task_due"] and state_path.exists()


async def test_scan_task_due_rerarms_on_reschedule(trig_env):
    cfg, gw, db, state, state_path = trig_env
    svc = TaskService(db)
    n = dt.datetime.now()
    at = n + dt.timedelta(minutes=12)
    t = await svc.create("改期的任务", due_at=n + dt.timedelta(minutes=40))
    await scan_task_due(cfg, gw, db, state, state_path, None, at)
    assert await _inbox_count(db) == 1
    # 改期到新的临期时间 → 重新武装, 可再次提醒(新到期时间离"改期这一刻"仍超过预提醒窗口)
    await svc.update(t.id, due_at=n + dt.timedelta(minutes=35))
    await scan_task_due(cfg, gw, db, state, state_path, None, at)
    assert await _inbox_count(db) == 2


async def test_scan_task_due_gate_blocks(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    cfg.proactivity.level = 0  # 纯被动: 不扫描不落库
    n = dt.datetime.now()
    await TaskService(db).create("到期的事", due_at=n + dt.timedelta(minutes=5))
    assert not gate(cfg, "p0")
    await scan_task_due(cfg, FakeGateway(cfg), db, {}, tmp_path / "st.json", None, n)
    assert await _inbox_count(db) == 0


async def test_scan_task_due_waits_for_fresh_short_task(trig_env):
    """刚说"五分钟后提醒我"的待办不提前催: 建出来时离到期不足预提醒窗口, 到点才提醒(T48).

    以前 13:14 说"过两分钟去接水", 13:14:12 就收到"该起身去接杯水啦"。
    """
    cfg, gw, db, state, state_path = trig_env
    svc = TaskService(db)
    n = dt.datetime.now()
    await svc.create("五分钟后接水", due_at=n + dt.timedelta(minutes=5))
    await scan_task_due(cfg, gw, db, state, state_path, None, n)
    assert await _inbox_count(db) == 0, "刚建的短期待办不该立刻被预提醒"
    await scan_task_due(cfg, gw, db, state, state_path, None, n + dt.timedelta(minutes=6))
    assert await _inbox_count(db) == 1, "到点后要提醒"


async def test_scan_task_due_stops_nagging_long_overdue(trig_env):
    """逾期超过两天的事不再每天点名, 仍留在待办的逾期列表里(T48).

    账本里曾有 7 条九、十月的旧待办, 每天第一次扫描都合成一条"该处理了"。
    """
    cfg, gw, db, state, state_path = trig_env
    svc = TaskService(db)
    n = dt.datetime.now()
    recent = await svc.create("前天的事", due_at=n - dt.timedelta(days=1, hours=23))
    old = await svc.create("上个月的事", due_at=n - dt.timedelta(days=30))
    await scan_task_due(cfg, gw, db, state, state_path, None, n)
    assert await _inbox_count(db) == 1, "只有近两天内逾期的那条被点名"
    from echo.db import Message
    async with db() as s:
        rows = list((await s.execute(select(Message).where(Message.role == "assistant"))).scalars().all())
    assert recent.id in rows[0].meta["task_ids"] and old.id not in rows[0].meta["task_ids"]


async def test_scan_task_due_nag_window_restarts_after_snooze(trig_env):
    """延后期满后有一段新的点名期: 用户明确"延后 3 天"的事, 期满那天就该回来提醒(T48)."""
    cfg, gw, db, state, state_path = trig_env
    svc = TaskService(db)
    n = dt.datetime.now()
    t = await svc.create("延后的事", due_at=n - dt.timedelta(days=10))   # 早已过了点名期
    await scan_task_due(cfg, gw, db, state, state_path, None, n)
    assert await _inbox_count(db) == 0, "拖了十天的事不再点名"
    await svc.update(t.id, snooze_days=3, explicit_postpone=True)
    state.clear()
    await scan_task_due(cfg, gw, db, state, state_path, None, n + dt.timedelta(days=4))
    assert await _inbox_count(db) == 1, "延后期满后恢复提醒"


# ---- 久违话题 + 意图(T5/T27) ------------------------------------------

async def test_stale_picks_old_active(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    eng = MemoryEngine(cfg, FakeGateway(cfg), db)
    old_id = await eng.add("用户想学 Rust", "intention")
    await eng.add("用户最近在搬家", "fact")
    # 把一条记忆的 updated_at 拨回 30 天前
    async with db() as s, s.begin():
        m = await s.get(Memory, old_id)
        m.updated_at = dt.datetime.now() - dt.timedelta(days=30)
    stale = await eng.stale(k_days=14)
    assert [m.id for m in stale] == [old_id]
    assert (await eng.stale(k_days=31)) == []


async def test_intention_mention_bump_on_merge_update(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    mid = await eng.add("用户想学 Rust", "intention")
    gw.extract_reply = '[{"content":"用户想学 Rust","kind":"intention"}]'
    gw.merge_reply = f'{{"action":"update","target_id":"{mid}","content":"用户想学 Rust 并做桌面工具"}}'
    await eng.extract_from_conversation([{"role": "user", "content": "我又想起想学 Rust 了"}])
    m = await eng.by_id(mid)
    assert m.mention_count == 2
    assert [x.id for x in await eng.top_intentions(min_mentions=2)] == [mid]


async def test_top_intentions_filters_low_mention(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    eng = MemoryEngine(cfg, FakeGateway(cfg), db)
    await eng.add("用户想开咖啡店", "intention")  # mention_count=1, 低于阈值
    assert (await eng.top_intentions(min_mentions=2)) == []


# ---- 延后计数与预设(T3/T27) -------------------------------------------

def test_is_postponed_rules():
    d1 = dt.datetime(2026, 9, 1, 9, 0)
    d2 = dt.datetime(2026, 9, 3, 9, 0)
    assert is_postponed(d1, d2)         # 往后改期
    assert not is_postponed(None, d1)   # 首次给无期任务设到期不算
    assert not is_postponed(d2, d1)     # 提前(收紧)不算
    assert not is_postponed(d1, d1)     # 原地不动不算


def test_resolve_snooze_preset():
    now = dt.datetime.now()
    tomorrow = resolve_snooze_preset("tomorrow")
    assert tomorrow.date() == (now + dt.timedelta(days=1)).date() and tomorrow.hour == 9
    three = resolve_snooze_preset("3d")
    assert three.date() == (now + dt.timedelta(days=3)).date()
    weekend = resolve_snooze_preset("weekend")
    assert weekend.weekday() == 5 and weekend > now          # 周六
    monday = resolve_snooze_preset("next_monday")
    assert monday.weekday() == 0 and monday > now            # 下周一
    with pytest.raises(ValueError):
        resolve_snooze_preset("yesterday")


async def test_task_service_snooze_count(tmp_path, db):
    svc = TaskService(db)
    t = await svc.create("拖了又拖", due_at=dt.datetime(2026, 9, 1, 9, 0))
    await svc.update(t.id, due_at=dt.datetime(2026, 9, 2, 9, 0))
    await svc.update(t.id, snooze_days=1.0)
    got = await svc.get(t.id)
    assert got.snooze_count == 2
    await svc.update(t.id, due_at=dt.datetime(2026, 9, 2, 8, 0))  # 提前 → 不计
    assert (await svc.get(t.id)).snooze_count == 2
    await svc.update(t.id, status="done")
    assert (await svc.get(t.id)).snooze_count == 2  # 完成不清零(留点名历史)


async def test_tool_snooze_preset(tmp_path, db):
    """对话说'推迟到下周一' → 预设解析落库且计一次延后(T3 验收)."""
    from echo.agent.tools import ToolRegistry
    reg = ToolRegistry(MemoryEngine(make_test_cfg(tmp_path), FakeGateway(make_test_cfg(tmp_path)), db), db)
    t = await TaskService(db).create("写周报", due_at=dt.datetime(2026, 9, 1, 9, 0))
    r = await reg.execute("update_task", {"id": t.id[:8], "snooze_preset": "next_monday"})
    assert r["ok"] is True
    got = await TaskService(db).get(t.id)
    assert got.due_at.weekday() == 0 and got.due_at > dt.datetime.now()
    assert got.snooze_count == 1
    bad = await reg.execute("update_task", {"id": t.id[:8], "snooze_preset": "sometime"})
    assert bad["ok"] is False and "未知延后预设" in bad["error"]


# ---- 配置 API(T28: 主动性等级页面可编辑) -------------------------------

def test_proactivity_config_roundtrip(tmp_path, monkeypatch):
    cfg = make_test_cfg(tmp_path)
    cfg.llm.api_key = "orig-key"
    cfg._path = tmp_path / "config.yaml"  # 与 test_push_channel 同款手动装配
    cfg._raw = cfg.model_dump(include=set(Config.EDITABLE_SECTIONS))
    fake = FakeGateway(cfg)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: fake)
    app = create_app(cfg, config_path=str(tmp_path / "config.yaml"))
    with TestClient(app) as c:
        d = c.get("/api/config").json()
        assert d["proactivity"]["level"] == 4  # 默认全开
        r = c.put("/api/config", json={"proactivity": {"level": 2, "stale_days": 0}})
        assert r.status_code == 200
        assert cfg.proactivity.level == 2 and cfg.proactivity.stale_days == 0
        assert gate(cfg, "p0") and not gate(cfg, "p1")  # 即时生效: 仅到期提醒
        import yaml
        saved = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
        assert saved["proactivity"]["level"] == 2  # 已持久化


# ---- Today 整合页(T29) ------------------------------------------------

async def test_today_endpoint(tmp_path):
    """五段聚合: 今日/逾期待办、连延点名、高提及意图、休眠意图、素材. 直接调路由函数."""
    from echo.api.routes.today import get_today
    from echo.api.state import AppState
    from echo.db import init_db

    cfg = make_test_cfg(tmp_path)
    st = AppState(cfg)
    await init_db(st.engine)
    now = dt.datetime.now()
    svc = TaskService(st.sm)
    await svc.create("今天要交的", due_at=now + dt.timedelta(hours=2))
    await svc.create("昨天该做的", due_at=now - dt.timedelta(days=1))
    await svc.create("下周的", due_at=now + dt.timedelta(days=7))
    drag = await svc.create("拖了四次的事", due_at=now + dt.timedelta(days=7))
    for _ in range(4):
        await svc.update(drag.id, snooze_days=1.0)
    eng = st.memory
    hot = await eng.add("用户想学 Rust", "intention")
    async with st.sm() as s, s.begin():
        (await s.get(Memory, hot)).mention_count = 3
    old_i = await eng.add("用户想装修成奶油风", "intention")
    await eng.add("用户收藏的 Agent 架构图", "episode")
    async with st.sm() as s, s.begin():
        (await s.get(Memory, old_i)).updated_at = now - dt.timedelta(days=30)

    d = await get_today(st=st)
    assert len(d["today_tasks"]) == 2  # 今日 + 逾期, 不含下周
    assert d["nudge"]["title"] == "拖了四次的事" and d["nudge"]["snooze_count"] >= 4
    assert any(m["content"] == "用户想学 Rust" for m in d["intentions"])
    assert any(m["content"] == "用户想装修成奶油风" for m in d["longago"])
    assert d["inbox_count"] >= 1 and any("架构图" in m["content"] for m in d["inbox"])
    await st.engine.dispose()


# ---- 每日计划(T2) / 待办视图(T1) / 投递箱过滤(T7) ----------------------

async def test_daily_plan_writes_priority(tmp_path, db):
    """计划生成: 优先级写回 + top 提炼; 模型编造的 id 不写回(T13)."""
    from echo.services.planner import generate_daily_plan
    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    svc = TaskService(db)
    urgent = await svc.create("今天必须交的", due_at=dt.datetime.now() + dt.timedelta(hours=3))
    later = await svc.create("下周的事", due_at=dt.datetime.now() + dt.timedelta(days=6))
    eng = MemoryEngine(cfg, gw, db)
    await eng.add("用户想学 Rust", "intention")
    gw.plan_reply = (
        f'{{"top": ["{urgent.id}", "deadbeef"], '
        f'"priorities": [{{"id": "{urgent.id}", "priority": 1}}, '
        f'{{"id": "{later.id}", "priority": 3}}, {{"id": "deadbeef", "priority": 1}}], '
        f'"note": "先交报告"}}')
    result = await generate_daily_plan(cfg, gw, db)
    assert result["top"] == ["今天必须交的"]  # 编造的 id 不进 top
    assert (await svc.get(urgent.id)).priority == 1
    assert (await svc.get(later.id)).priority == 3
    assert result["planned"] == 2 and result["note"] == "先交报告"


async def test_daily_plan_empty_tasks(tmp_path, db):
    from echo.services.planner import generate_daily_plan
    cfg = make_test_cfg(tmp_path)
    result = await generate_daily_plan(cfg, FakeGateway(cfg), db)
    assert result["planned"] == 0 and "没有待办" in result["note"]


async def test_task_view_filters(tmp_path):
    """T1: day=今日+逾期+无日期 / week=未来7天含逾期+无日期 / all=全部. 直接调路由函数."""
    from echo.api.routes.tasks import list_tasks
    from echo.api.state import AppState
    from echo.db import init_db

    st = AppState(make_test_cfg(tmp_path))
    await init_db(st.engine)
    now = dt.datetime.now()
    svc = TaskService(st.sm)
    await svc.create("逾期", due_at=now - dt.timedelta(days=1))
    await svc.create("今天", due_at=now + dt.timedelta(hours=2))
    await svc.create("三天后", due_at=now + dt.timedelta(days=3))
    await svc.create("下月", due_at=now + dt.timedelta(days=30))
    await svc.create("无时间")
    day = await list_tasks(status="open", view="day", st=st)
    assert [t["title"] for t in day] == ["逾期", "今天", "无时间"]  # 无日期也进 day, 排最后
    week = await list_tasks(status="open", view="week", st=st)
    assert [t["title"] for t in week] == ["逾期", "今天", "三天后", "无时间"]
    rows = await list_tasks(status="open", view="all", st=st)
    assert len(rows) == 5
    assert rows[0]["title"] == "逾期"  # 逾期最先, 其后按优先级→到期
    await st.engine.dispose()


async def test_memories_kind_filter(tmp_path, db):
    """T7: 投递箱只列 episode."""
    cfg = make_test_cfg(tmp_path)
    eng = MemoryEngine(cfg, FakeGateway(cfg), db)
    await eng.add("用户收藏的架构图", "episode")
    await eng.add("用户想学 Rust", "intention")
    await eng.add("用户喜欢安静", "profile")
    items = await eng.recent(limit=50, kind="episode")
    assert [m.content for m in items] == ["用户收藏的架构图"]


async def test_merge_pipeline_single_embedding(tmp_path, db):
    """T13: 合并管线同文本只 embed 一次(检索与存储共用), 旧实现重复调 2 次."""
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="test-embed"))
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    gw.extract_reply = '[{"content":"用户喜欢周末徒步","kind":"profile"}]'
    gw.merge_reply = '{"action":"add"}'
    await eng.extract_from_conversation([{"role": "user", "content": "我周末常去徒步"}])
    assert gw.embed_calls == 1  # 旧实现: similar 一次 + add 一次 = 2


async def test_scan_task_due_respects_snooze(trig_env):
    """延后(snoozed_until)窗内的逾期待办不再每天点名, 延后期满恢复提醒.

    以前扫描只看 due_at: 用户明确"延后 3 天"的待办, 第二天起照样每天被点名,
    与上下文注入的"(延后至MM-DD)"自相矛盾。
    """
    cfg, gw, db, state, state_path = trig_env
    svc = TaskService(db)
    n = dt.datetime.now()
    t = await svc.create("延后中的事", due_at=n - dt.timedelta(days=2))
    await scan_task_due(cfg, gw, db, state, state_path, None, n)
    assert await _inbox_count(db) == 1                     # 首次逾期照常提醒
    await svc.update(t.id, snooze_days=3, explicit_postpone=True)
    state.clear()                                          # 模拟第二天的新账本
    n2 = n + dt.timedelta(days=1)
    await scan_task_due(cfg, gw, db, state, state_path, None, n2)
    assert await _inbox_count(db) == 1, "延后窗内不应再点名"
    state.clear()
    n3 = n + dt.timedelta(days=4)
    await scan_task_due(cfg, gw, db, state, state_path, None, n3)
    assert await _inbox_count(db) == 2, "延后期满应恢复提醒"
