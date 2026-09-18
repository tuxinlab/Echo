"""记忆审计 API 补充测试: PATCH 入参防御.

独立成文件避免与 test_api.py 的主链路测试耦合(并行开发防冲突)。
"""
import pytest
from fastapi.testclient import TestClient

from conftest import FakeGateway, make_test_cfg
from echo.api import create_app
from echo.api import state as api_state
from echo.db import Memory


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg = make_test_cfg(tmp_path)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
    with TestClient(create_app(cfg)) as c:
        yield c


def _seed_memory(c, content: str = "用户喜欢黑咖啡", kind: str = "profile") -> str:
    st = c.app.state.st

    async def seed():
        async with st.sm() as s, s.begin():
            m = Memory(content=content, kind=kind)
            s.add(m)
            await s.flush()
            return m.id

    return c.portal.call(seed)


def test_patch_rejects_invalid_status(client):
    """非法 status: 明确拒绝(ok=false), 且不误报成功、不篡改现值."""
    mid = _seed_memory(client)
    r = client.patch(f"/api/memories/{mid}", json={"status": "hacked"}).json()
    assert r["ok"] is False and "非法 status" in r["error"]
    row = client.get("/api/memories").json()[0]
    assert row["status"] == "unconfirmed"  # 未被改动


def test_patch_valid_status_still_works(client):
    mid = _seed_memory(client)
    r = client.patch(f"/api/memories/{mid}",
                     json={"status": "shelved", "importance": 3}).json()
    assert r["ok"] is True
    row = client.get("/api/memories").json()[0]
    assert row["status"] == "shelved" and row["importance"] == 3
