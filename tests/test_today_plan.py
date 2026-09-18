"""今日计划落盘与面板展示(T2+T29 收尾): 计划当天可见、隔日过期."""
import json

import pytest
from fastapi.testclient import TestClient

from conftest import FakeGateway, make_test_cfg
from echo.api import create_app
from echo.api import state as api_state
from echo.db import Task
from echo.services.planner import _plan_path, generate_daily_plan


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg = make_test_cfg(tmp_path)
    fake = FakeGateway(cfg)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: fake)
    with TestClient(create_app(cfg)) as c:
        c.fake = fake
        yield c


def _seed_task(c, title: str) -> str:
    st = c.app.state.st

    async def seed():
        async with st.sm() as s, s.begin():
            t = Task(title=title)
            s.add(t)
            await s.flush()
            return t.id

    return c.portal.call(seed)


def test_plan_persisted_and_surfaced_in_today(client):
    mid = _seed_task(client, "给猫买粮")
    client.fake.plan_reply = (f'{{"top":["{mid}"],"priorities":'
                              f'[{{"id":"{mid}","priority":1}}],"note":"上午先喂猫"}}')
    r = client.post("/api/today/plan").json()
    assert r["ok"] and r["top"] == ["给猫买粮"]
    # 计划已落盘且当天有效
    data = json.loads(_plan_path(client.app.state.st.cfg).read_text(encoding="utf-8"))
    assert data["top"] == ["给猫买粮"] and data["note"] == "上午先喂猫"
    # Today 聚合带出计划
    today = client.get("/api/today").json()
    assert today["plan"]["note"] == "上午先喂猫"
    assert today["plan"]["top"] == ["给猫买粮"]


def test_stale_plan_not_surfaced(client):
    _seed_task(client, "旧任务")
    client.fake.plan_reply = '{"top": [], "priorities": [], "note": "旧计划"}'
    client.post("/api/today/plan").json()
    path = _plan_path(client.app.state.st.cfg)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["date"] = "2000-01-01"  # 伪造为隔日计划
    path.write_text(json.dumps(data), encoding="utf-8")
    assert client.get("/api/today").json()["plan"] is None  # 隔日自然过期


def test_empty_day_plan_still_persisted(tmp_path, db):
    """没有待办也落盘('今天没有待办'), 面板能给出解释而不是静默."""
    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    result = __import__("asyncio").run(generate_daily_plan(cfg, gw, db))
    assert result["planned"] == 0 and "没有待办" in result["note"]
    data = json.loads(_plan_path(cfg).read_text(encoding="utf-8"))
    assert data["top"] == [] and "没有待办" in data["note"]
