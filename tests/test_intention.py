"""意图生命周期测试(T34): 放下/复活/自动搁置/回访排除/P2 复活消息预算."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from conftest import FakeGateway, make_test_cfg
from echo.api import create_app
from echo.api import state as api_state
from echo.db import Memory, Message
from echo.memory import MemoryEngine
from echo.services.triggers import scan_intention_revival


async def _backdate(sm, mid: str, days: int) -> None:
    """把记忆的 updated_at 拨回到 days 天前(stale 的时间窗口条件)."""
    async with sm() as s, s.begin():
        await s.execute(update(Memory).where(Memory.id == mid)
                        .values(updated_at=dt.datetime.now() - dt.timedelta(days=days)))


async def _inbox_revivals(sm) -> int:
    async with sm() as s:
        rows = list((await s.execute(
            select(Message).where(Message.role == "assistant"))).scalars().all())
    return sum(1 for m in rows if (m.meta or {}).get("trigger") == "intention_revival")


@pytest.fixture
def engine_(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    return MemoryEngine(cfg, gw, db), cfg, gw, db


# ---- 放下/复活(T34 核心) -----------------------------------------------

async def test_shelve_once_downgrades_but_keeps_visible(engine_):
    eng, _, _, db = engine_
    mid = await eng.add("用户想学 Rust", "intention", importance=6)
    await eng.bump_mention(mid)  # mention=2, 进 top_intentions
    r = await eng.shelve(mid)
    assert r == {"ok": True, "shelved": False, "shelve_count": 1}
    m = await eng.by_id(mid)
    assert m.importance == 5 and m.status == "unconfirmed"  # 只降档, 未搁置
    assert len(await eng.top_intentions()) == 1  # 仍在点名


async def test_shelve_twice_auto_shelves_and_exits_revival(engine_):
    eng, _, _, db = engine_
    mid = await eng.add("用户想研究 Second-Me", "intention", importance=6)
    await eng.bump_mention(mid)
    await _backdate(db, mid, days=30)
    await eng.shelve(mid)
    r = await eng.shelve(mid)
    assert r["shelved"] is True
    assert await eng.top_intentions() == []             # Today 💭 消失
    assert await eng.stale(14, kind="intention") == []  # 简报回访消失
    shelved = await eng.shelved_intentions()
    assert [m.id for m in shelved] == [mid]             # 审计页"已放下"组可查
    m = await eng.by_id(mid)
    assert m.active and m.valid_until is None           # 仍现行有效, recall 仍可检索


async def test_revive_restores_intent(engine_):
    eng, _, _, _ = engine_
    mid = await eng.add("用户想做一个 MCP 调度工具", "intention", importance=5)
    await eng.bump_mention(mid)
    await eng.shelve(mid)
    await eng.shelve(mid)
    r = await eng.revive(mid)
    assert r["ok"] and r["mention_count"] == 3   # 复活算一次提及
    m = await eng.by_id(mid)
    assert m.status == "confirmed"               # 复活 = 一次用户确认
    assert m.shelve_count == 0                   # 放下计数清零
    assert m.importance == 4                     # 降两档又升一档
    assert len(await eng.top_intentions()) == 1  # 重新进入点名


async def test_reflect_downgrades_dusty_intentions(engine_):
    """睡眠反思的确定性预扫: 长期无人问津的意图降一档(T34 软出口), 不搁置不删除."""
    eng, _, _, db = engine_
    mid = await eng.add("用户想学水彩画", "intention", importance=6)
    await _backdate(db, mid, days=60)  # stale_days=14 → 两倍阈值 28 天, 60 天够
    stats = await eng.reflect()
    assert stats["downgraded"] == 1
    m = await eng.by_id(mid)
    assert m.importance == 5
    assert m.status == "unconfirmed"  # 只降档: 搁置与否由用户点「放下」决定


# ---- API: shelve/revive 端点 + status 过滤 ------------------------------

def test_shelve_revive_api_flow(tmp_path, monkeypatch):
    """HTTP 全流程: shelve 两次进「已放下」→ status=shelved 可查 → revive 复活."""
    cfg = make_test_cfg(tmp_path)
    fake = FakeGateway(cfg)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: fake)
    with TestClient(create_app(cfg)) as c:
        st = c.app.state.st

        async def seed():
            async with st.sm() as s, s.begin():
                m = Memory(content="用户想装修成奶油中古风", kind="intention",
                           mention_count=2)
                s.add(m)
                await s.flush()
                return m.id

        mid = c.portal.call(seed)
        r = c.post(f"/api/memories/{mid}/shelve").json()
        assert r["ok"] and r["shelved"] is False and r["shelve_count"] == 1
        r = c.post(f"/api/memories/{mid}/shelve").json()
        assert r["shelved"] is True
        # 常规列表仍含(灰显展示, 带 😴 已放下 chip), status=shelved 过滤可单独查
        rows = c.get("/api/memories?kind=intention").json()
        assert rows[0]["status"] == "shelved"
        rows = c.get("/api/memories?status=shelved").json()
        assert [m["id"] for m in rows] == [mid]                    # 「已放下」组可见
        assert rows[0]["shelve_count"] == 2
        assert c.post(f"/api/memories/{mid}/revive").json()["ok"] is True
        rows = c.get("/api/memories?kind=intention").json()
        assert rows[0]["status"] == "confirmed" and rows[0]["mention_count"] == 3
        assert c.get("/api/memories?status=shelved").json() == []


# ---- P2 意图复活消息(预算门 + 同意图 7 天不重复) -------------------------

@pytest.fixture
def trig_env(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    cfg.proactivity.level = 4
    gw = FakeGateway(cfg)
    return cfg, gw, db, {}, tmp_path / "st.json"


async def test_revival_fires_within_budget_then_quota_stops(trig_env):
    cfg, gw, db, state, state_path = trig_env
    eng = MemoryEngine(cfg, gw, db)
    mid = await eng.add("用户想学 Rust", "intention", importance=6)
    await eng.bump_mention(mid)
    await _backdate(db, mid, days=30)
    n = dt.datetime.now()
    await scan_intention_revival(cfg, gw, db, state, state_path, None, n)
    assert await _inbox_revivals(db) == 1
    assert state["p2"]["count"] == 1                      # P2 预算已记账
    assert mid in state["intention_revival"]              # 账本记下它, 7 天内不重复
    # 同一天再来: level4 每日限额 1 条 → 沉默
    await scan_intention_revival(cfg, gw, db, state, state_path, None,
                                 n + dt.timedelta(minutes=30))
    assert await _inbox_revivals(db) == 1


async def test_revival_suppresses_same_intent_7_days(trig_env):
    cfg, gw, db, state, state_path = trig_env
    cfg.proactivity.level = 5  # 每日 2 条, 允许跨天多次观察
    eng = MemoryEngine(cfg, gw, db)
    a = await eng.add("用户想学 Rust", "intention", importance=7)
    await eng.bump_mention(a)
    b = await eng.add("用户想研究 Hindsight", "intention", importance=5)
    await eng.bump_mention(b)
    await _backdate(db, a, days=30)
    await _backdate(db, b, days=30)
    n = dt.datetime.now()
    await scan_intention_revival(cfg, gw, db, state, state_path, None, n)
    assert state["intention_revival"].get(a)  # 重要性高的先被提起
    # 次日(预算重置): A 还在 7 天静默期内 → 改提 B
    n2 = n + dt.timedelta(days=1)
    await scan_intention_revival(cfg, gw, db, state, state_path, None, n2)
    assert state["intention_revival"].get(b)
    assert await _inbox_revivals(db) == 2
    # 再过 5 小时(限额 2 未满): A/B 都在静默期 → 沉默, 不硬凑
    await scan_intention_revival(cfg, gw, db, state, state_path, None,
                                 n2 + dt.timedelta(hours=5))
    assert await _inbox_revivals(db) == 2


async def test_revival_silent_when_fresh_or_low_level(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    cfg.proactivity.level = 4
    gw = FakeGateway(cfg)
    state: dict = {}
    state_path = tmp_path / "st.json"
    eng = MemoryEngine(cfg, gw, db)
    await eng.add("用户昨天才说的想法", "intention")  # 不够 stale → 无候选
    n = dt.datetime.now()
    await scan_intention_revival(cfg, gw, db, state, state_path, None, n)
    assert await _inbox_revivals(db) == 0
    assert "p2" not in state  # 没发消息就不占预算
    # 候选存在但等级不够(P2 需 level>=4)
    cfg.proactivity.level = 3
    mid = await eng.add("用户想学 Rust", "intention", importance=6)
    await _backdate(db, mid, days=30)
    await scan_intention_revival(cfg, gw, db, state, state_path, None, n)
    assert await _inbox_revivals(db) == 0


async def test_revival_failure_backs_off_for_the_day(trig_env):
    """LLM 挂了: 失败当天记一笔不再重试(不每 30s 敲网关), 成功即清标记."""
    cfg, gw, db, state, state_path = trig_env
    eng = MemoryEngine(cfg, gw, db)
    mid = await eng.add("用户想学 Rust", "intention", importance=6)
    await eng.bump_mention(mid)
    await _backdate(db, mid, days=30)
    n = dt.datetime.now()

    async def boom(*a, **k):
        raise RuntimeError("网关挂了")

    gw.complete = boom
    await scan_intention_revival(cfg, gw, db, state, state_path, None, n)
    assert await _inbox_revivals(db) == 0
    assert state["intention_revival_fail"] == f"{n:%Y-%m-%d}"
    assert "p2" not in state  # 失败不占预算
    # 同天再扫: 失败标记直接拦下, 网关不再被调用
    called: list[int] = []

    async def spy(*a, **k):
        called.append(1)
        return "还在想 Rust 吗"

    gw.complete = spy
    await scan_intention_revival(cfg, gw, db, state, state_path, None,
                                 n + dt.timedelta(minutes=1))
    assert called == []
    assert await _inbox_revivals(db) == 0
    # 次日: 恢复正常(实例属性 del 后回落到类方法), 失败标记不跨天
    del gw.complete
    await scan_intention_revival(cfg, gw, db, state, state_path, None,
                                 n + dt.timedelta(days=1))
    assert await _inbox_revivals(db) == 1
