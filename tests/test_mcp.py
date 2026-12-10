"""MCP 出口测试(T31): 握手/工具清单/工具调用/鉴权/默认关闭."""
import datetime as dt
import json

import pytest
import yaml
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
                     "echo_design_pet", "echo_update_task", "echo_forget",
                     "echo_add_event", "echo_list_events", "echo_delete_event",
                     "echo_trends", "echo_profiles", "echo_draft_pet_prompt",
                     "echo_memories", "echo_memory_action"}  # T51 捏猫 / T59 能力补全 / T60 记忆数据面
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


def test_update_task_roundtrip(mcp_client):
    """echo_update_task: 建待办→勾完成→出现在已完成列表; 不存在的 id 返回 ok=False."""
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_create_task",
                       "arguments": {"title": "还信用卡"}})).json()
    tid = json.loads(r["result"]["content"][0]["text"])["id"]
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_update_task",
                       "arguments": {"id": tid, "status": "done"}})).json()
    data = json.loads(r["result"]["content"][0]["text"])
    assert data["ok"] and data["status"] == "done"
    res = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_tasks", "arguments": {"status": "done"}})).json()
    data = json.loads(res["result"]["content"][0]["text"])
    assert any("还信用卡" in t["title"] for t in data["tasks"])
    # 错误路径: 待办不存在 → 工具层 ok=False(而非 JSON-RPC error)
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_update_task",
                       "arguments": {"id": "nope", "status": "done"}})).json()
    assert json.loads(r["result"]["content"][0]["text"])["ok"] is False


def test_forget_memory_roundtrip(mcp_client):
    """echo_forget: 记住→忘掉→召回不再出现."""
    mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_remember",
                       "arguments": {"content": "用户的猫叫煤球", "kind": "fact"}}))
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_forget",
                       "arguments": {"query": "猫叫煤球"}})).json()
    data = json.loads(r["result"]["content"][0]["text"])
    assert data["ok"] and "煤球" in data["forgot"]
    res = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_recall",
                       "arguments": {"query": "煤球"}})).json()
    data = json.loads(res["result"]["content"][0]["text"])
    assert not any("煤球" in m["content"] for m in data["memories"])


def test_events_roundtrip(mcp_client):
    """日程三件套: 建日程→列表可见→删除→列表清空; 删不存在 → ok=False."""
    future = (dt.date.today() + dt.timedelta(days=30)).isoformat()  # list_events 只列未来日程
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_add_event",
                       "arguments": {"title": "项目汇报", "at": future}})).json()
    data = json.loads(r["result"]["content"][0]["text"])
    assert data["ok"] and data["title"] == "项目汇报"
    res = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_list_events", "arguments": {}})).json()
    events = json.loads(res["result"]["content"][0]["text"])["events"]
    assert any("项目汇报" in e["title"] for e in events)
    eid = next(e["id"] for e in events if "项目汇报" in e["title"])
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_delete_event", "arguments": {"id": eid}})).json()
    assert json.loads(r["result"]["content"][0]["text"])["ok"] is True
    res = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_list_events", "arguments": {}})).json()
    events = json.loads(res["result"]["content"][0]["text"])["events"]
    assert not any("项目汇报" in e["title"] for e in events)
    # 错误路径: 事件不存在
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_delete_event", "arguments": {"id": "beef"}})).json()
    assert json.loads(r["result"]["content"][0]["text"])["ok"] is False


def test_profiles_trends_and_pet_prompt(mcp_client):
    """T59 能力补全: 画像/趋势/写提示词也经 MCP 暴露 —— 外部 agent 不吃系统注入,
    画像与趋势没有工具就永远看不见(检索工具 echo_recall 只给按话题命中的条目)."""
    mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_remember",
                       "arguments": {"content": "用户喜欢周末徒步", "kind": "profile"}}))
    mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_remember",
                       "arguments": {"content": "用户在备战马拉松", "kind": "fact"}}))
    # 画像: kind=profile 的沉淀直接列出, 不经检索
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_profiles", "arguments": {}})).json()
    data = json.loads(r["result"]["content"][0]["text"])
    assert data["ok"] and any(
        "周末徒步" in p["content"] and p["kind"] == "profile" for p in data["profiles"])
    # 趋势: 近期活跃的 fact/intention(画像不掺和)
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_trends", "arguments": {}})).json()
    data = json.loads(r["result"]["content"][0]["text"])
    assert data["ok"] and any("马拉松" in t["content"] for t in data["topics"])
    assert not any(t["kind"] == "profile" for t in data["topics"])
    # 桌宠提示词: 纯模板生成, 不落库
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_draft_pet_prompt",
                       "arguments": {"description": "一只橘猫"}})).json()
    data = json.loads(r["result"]["content"][0]["text"])
    assert data["ok"] and "一只橘猫" in data["prompt"]
    assert data["actions"] == ["idle", "wander", "run", "click"]  # 缺省给全部四动作


def test_memories_browse_and_lifecycle_actions(mcp_client):
    """T60 记忆数据面: 外部 agent 不止能检索, 还能浏览过滤与驱动生命周期
    (确认/存疑/放下/复活/修改) —— 与审计页、意图生命周期同权."""
    mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_remember",
                       "arguments": {"content": "用户喜欢周末徒步", "kind": "profile"}}))
    mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_remember",
                       "arguments": {"content": "用户在备战马拉松", "kind": "intention"}}))
    # 浏览: kind 过滤只给画像; q 子串过滤
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_memories",
                       "arguments": {"kind": "profile"}})).json()
    data = json.loads(r["result"]["content"][0]["text"])
    assert data["ok"] and [m["kind"] for m in data["memories"]] == ["profile"]
    assert any("周末徒步" in m["content"] for m in data["memories"])
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_memories",
                       "arguments": {"q": "马拉松"}})).json()
    data = json.loads(r["result"]["content"][0]["text"])
    assert data["ok"] and len(data["memories"]) == 1
    mid = data["memories"][0]["id"]  # 8 位短 id: 后续动作靠它定位
    # 生命周期: 确认 → 状态翻 confirmed; 放下两次 → 自动 shelved; 复活 → 回到 confirmed
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_memory_action",
                       "arguments": {"id": mid, "action": "confirm"}})).json()
    data = json.loads(r["result"]["content"][0]["text"])
    assert data["ok"]
    mems = mcp_client.get("/api/memories").json()
    target = next(m for m in mems if m["id"].startswith(mid))
    assert target["status"] == "confirmed"
    for _ in range(2):
        mcp_client.post("/api/mcp", json=_rpc(
            "tools/call", {"name": "echo_memory_action",
                           "arguments": {"id": mid, "action": "shelve"}})).json()
    mems = mcp_client.get("/api/memories").json()
    target = next(m for m in mems if m["id"].startswith(mid))
    assert target["status"] == "shelved"  # 连续放下 2 次 → 自动搁置(T34)
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_memory_action",
                       "arguments": {"id": mid, "action": "revive"}})).json()
    data = json.loads(r["result"]["content"][0]["text"])
    assert data["ok"] and data["mention_count"] >= 2
    mems = mcp_client.get("/api/memories").json()
    target = next(m for m in mems if m["id"].startswith(mid))
    assert target["status"] == "confirmed"
    # 修改: 内容更新后按新内容可检索
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_memory_action",
                       "arguments": {"id": mid, "action": "edit",
                                     "content": "用户在备战全程马拉松"}})).json()
    assert json.loads(r["result"]["content"][0]["text"])["ok"]
    mems = mcp_client.get("/api/memories").json()
    assert any("全程马拉松" in m["content"] for m in mems)
    # 错误路径: 动作不认识 / id 不存在 → 工具层 ok=False
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_memory_action",
                       "arguments": {"id": mid, "action": "nope"}})).json()
    assert json.loads(r["result"]["content"][0]["text"])["ok"] is False
    r = mcp_client.post("/api/mcp", json=_rpc(
        "tools/call", {"name": "echo_memory_action",
                       "arguments": {"id": "beefcafe", "action": "confirm"}})).json()
    assert json.loads(r["result"]["content"][0]["text"])["ok"] is False


def test_switch_takes_effect_without_restart(tmp_path, monkeypatch):
    """设置页开关即时生效(T55): 原先 /api/mcp 在启动时按配置决定挂不挂, 改了开关必须重启后端。
    现在 handler 运行时读配置 —— 关着时 404, PUT 打开后立即可用, 关掉后立刻回到 404, 并落盘。"""
    cfg = make_test_cfg(tmp_path)                      # mcp.enabled 默认 False
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
    with TestClient(create_app(cfg)) as c:
        assert c.get("/api/config").json()["mcp"] == {"enabled": False}
        assert c.post("/api/mcp", json=_rpc("tools/list")).status_code == 404
        r = c.put("/api/config", json={"mcp": {"enabled": True}})
        assert r.status_code == 200 and r.json()["config"]["mcp"] == {"enabled": True}
        assert c.post("/api/mcp", json=_rpc("ping")).status_code == 200
        saved = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
        assert saved["mcp"]["enabled"] is True              # 落盘: 重启后仍是开着的
        # 第二次保存要带回新的磁盘版本(与设置页 putConfig 同一约定)
        r = c.put("/api/config", json={"mcp": {"enabled": False}, "version": r.json()["version"]})
        assert r.status_code == 200
        assert c.post("/api/mcp", json=_rpc("tools/list")).status_code == 404


def test_switch_rejects_invalid_values(tmp_path, monkeypatch):
    """开关只认布尔: 非法值/未知字段明确 400, 不能静默忽略后假报已保存。"""
    cfg = make_test_cfg(tmp_path)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
    with TestClient(create_app(cfg)) as c:
        assert c.put("/api/config", json={"mcp": {"enabled": "maybe"}}).status_code == 400
        r = c.put("/api/config", json={"mcp": {"nope": True}})
        assert r.status_code == 400 and "未知字段" in r.json()["detail"]
        assert c.get("/api/config").json()["mcp"] == {"enabled": False}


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
