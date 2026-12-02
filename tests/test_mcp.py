"""MCP 出口测试(T31): 握手/工具清单/工具调用/鉴权/默认关闭."""
import json

import pytest
from fastapi.testclient import TestClient

from conftest import FakeGateway, make_test_cfg
from echo.api import create_app
from echo.api import state as api_state


def _rpc(method: str, params: dict | None = None, req_id: int | str = 1) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}


@pytest.fixture
def mcp_client(tmp_path, monkeypatch):
    cfg = make_test_cfg(tmp_path)
    cfg.mcp.enabled = True
    fake = FakeGateway(cfg)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: fake)
    with TestClient(create_app(cfg)) as c:
        yield c


def test_disabled_by_default(tmp_path, monkeypatch):
    """默认关闭: 路由不挂载, /api/mcp 无 JSON-RPC 服务(静态托管兜底 404/405)."""
    cfg = make_test_cfg(tmp_path)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
    with TestClient(create_app(cfg)) as c:
        assert c.post("/api/mcp", json=_rpc("initialize")).status_code in (404, 405)


def test_initialize_and_tools_list(mcp_client):
    r = mcp_client.post("/api/mcp", json=_rpc(
        "initialize", {"protocolVersion": "2025-03-26"})).json()
    assert r["result"]["protocolVersion"] == "2024-11-05"  # 不支持的版本: 回落服务端版本(协商而非回显)
    r2 = mcp_client.post("/api/mcp", json=_rpc(
        "initialize", {"protocolVersion": "2024-11-05"})).json()
    assert r2["result"]["protocolVersion"] == "2024-11-05"  # 支持的版本: 原样沿用
    assert r["result"]["serverInfo"]["name"] == "echo"
    assert "tools" in r["result"]["capabilities"]
    # 通知(无 id) → 202 无响应体
    ntf = mcp_client.post("/api/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert ntf.status_code == 202
    tools = mcp_client.post("/api/mcp", json=_rpc("tools/list")).json()
    names = {t["name"] for t in tools["result"]["tools"]}
    assert names == {"echo_remember", "echo_recall", "echo_tasks", "echo_create_task",
                     "echo_design_pet"}  # T51: 外部 AI 也能捏参数猫
    assert all(t["inputSchema"]["type"] == "object" for t in tools["result"]["tools"])


def test_remember_then_recall_roundtrip(mcp_client):
    mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_remember",
                       "arguments": {"content": "用户的女儿小名叫糖糖",
                                     "kind": "fact", "importance": 8}}))
    res = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_recall",
                       "arguments": {"query": "糖糖"}})).json()
    payload = res["result"]
    assert payload["isError"] is False
    data = json.loads(payload["content"][0]["text"])
    assert data["ok"] and any("糖糖" in m["content"] for m in data["memories"])
    # 记忆进入 Echo 自身目录(UI 可见) —— 与聊天共享同一记忆库
    mems = mcp_client.get("/api/memories").json()
    assert any("糖糖" in m["content"] for m in mems)


def test_create_task_and_list(mcp_client):
    mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_create_task",
                       "arguments": {"title": "给猫买粮", "due_at": "2026-09-20"}}))
    res = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_tasks", "arguments": {}})).json()
    data = json.loads(res["result"]["content"][0]["text"])
    assert data["ok"] and any("给猫买粮" in t["title"] for t in data["tasks"])
    # 与 Echo 自身待办同源
    tasks = mcp_client.get("/api/tasks").json()
    assert any("给猫买粮" in t["title"] for t in tasks)


def test_unknown_tool_and_method(mcp_client):
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "nope", "arguments": {}})).json()
    assert r["error"]["code"] == -32602
    r = mcp_client.post("/api/mcp", json=_rpc("resources/list")).json()
    assert r["error"]["code"] == -32601


def test_auth_reused(tmp_path, monkeypatch):
    cfg = make_test_cfg(tmp_path)
    cfg.mcp.enabled = True
    cfg.auth.tokens = ["secret-token"]
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
    with TestClient(create_app(cfg)) as c:
        assert c.post("/api/mcp", json=_rpc("tools/list")).status_code == 401
        ok_h = {"Authorization": "Bearer secret-token"}
        assert c.post("/api/mcp", json=_rpc("tools/list"), headers=ok_h).status_code == 200
        assert c.post("/api/mcp", json=_rpc("tools/list"),
                      params={"token": "secret-token"}).status_code == 200
