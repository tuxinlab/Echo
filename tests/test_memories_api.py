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


# ---- T38 对话内徽章: 8 位短 id 直达操作 ----------------------------------

def test_confirm_via_short_ref(client):
    """对话内徽章只带 8 位短 id: 前缀唯一时解析成功; 不存在/含糊时明确拒绝."""
    mid = _seed_memory(client, "用户喜欢周末徒步")
    r = client.post(f"/api/memories/{mid[:8]}/confirm").json()
    assert r["ok"] is True
    row = client.get("/api/memories").json()[0]
    assert row["status"] == "confirmed"
    r2 = client.post("/api/memories/zzzzzzzz/confirm").json()
    assert r2["ok"] is False


def test_unsure_via_short_ref_downgrades_once(client):
    mid = _seed_memory(client, "用户喜欢夜跑")
    r = client.post(f"/api/memories/{mid[:8]}/unsure").json()
    assert r["ok"] is True
    row = client.get("/api/memories").json()[0]
    assert row["status"] == "unsure"
    # 连点 ? 不再重复降档
    client.post(f"/api/memories/{mid[:8]}/unsure")
    row2 = client.get("/api/memories").json()[0]
    assert row2["importance"] == row["importance"]


# ---- T39 向量指纹状态端点 -------------------------------------------------

def test_embedding_status_reports_zero_without_config(client):
    r = client.get("/api/memories/embedding_status").json()
    assert r["model"] == "" and r["mismatch"] == 0  # 未配 embedding: 恒健康


# ---- T42 召回追踪字段随行 -------------------------------------------------

def test_memory_row_carries_recall_tracking(client):
    """审计页"被想起 N 次 · 最近时间"的数据源: last_recalled_at 随列表返回。"""
    mid = _seed_memory(client, "用户喜欢黑咖啡")
    row = client.get("/api/memories").json()[0]
    assert row["recall_count"] == 0 and row["last_recalled_at"] is None
    client.post(f"/api/memories/{mid[:8]}/confirm")   # 借 confirm 路由走一次短 id 解析
    row2 = client.get("/api/memories").json()[0]
    assert row2["status"] == "confirmed"
    assert "last_recalled_at" in row2 and "recall_count" in row2
