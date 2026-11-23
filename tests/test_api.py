"""API 集成测试: 认证 / 附件白名单 / 任务 / 会话 / 聊天 SSE(假网关)."""
import hashlib
import json
import time

import pytest
from fastapi.testclient import TestClient

from conftest import FakeGateway, make_test_cfg
from echo.api import create_app
from echo.api import state as api_state


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg = make_test_cfg(tmp_path)
    fake = FakeGateway(cfg)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: fake)
    app = create_app(cfg)
    with TestClient(app) as c:
        yield c, fake


def _sse_events(text: str) -> list[dict]:
    evs = []
    for block in text.split("\n\n"):
        for line in block.split("\n"):
            if line.startswith("data: "):
                evs.append(json.loads(line[6:]))
    return evs


class TestAuth:
    def test_no_token_required_by_default(self, client):
        c, _ = client
        assert c.get("/api/health").status_code == 200

    def test_token_enforced(self, tmp_path, monkeypatch):
        cfg = make_test_cfg(tmp_path)
        cfg.auth.tokens = ["secret-token"]
        fake = FakeGateway(cfg)
        monkeypatch.setattr(api_state, "LLMGateway", lambda c: fake)
        with TestClient(create_app(cfg)) as c:
            assert c.get("/api/health").status_code == 401
            assert c.get("/api/health",
                         headers={"Authorization": "Bearer secret-token"}).status_code == 200
            assert c.get("/api/health?token=secret-token").status_code == 200
            assert c.get("/api/health",
                         headers={"Authorization": "Bearer wrong"}).status_code == 401


class TestAttachments:
    def test_html_rejected(self, client):
        c, _ = client
        r = c.post("/api/attachments",
                   files={"file": ("evil.html", b"<script>alert(1)</script>", "text/html")})
        assert r.status_code == 415

    def test_svg_rejected(self, client):
        c, _ = client
        r = c.post("/api/attachments",
                   files={"file": ("x.svg", b"<svg onload=alert(1)>", "image/svg+xml")})
        assert r.status_code == 415

    def test_png_ok_and_served_nosniff(self, client):
        c, _ = client
        data = b"\x89PNG-fake-bytes"
        r = c.post("/api/attachments", files={"file": ("a.png", data, "image/png")})
        assert r.status_code == 200
        body = r.json()
        assert body["id"] == hashlib.sha256(data).hexdigest()
        g = c.get(f"/api/files/{body['id']}")
        assert g.status_code == 200
        assert g.headers["content-type"].startswith("image/png")
        assert g.headers["x-content-type-options"] == "nosniff"

    def test_pdf_and_txt_ok(self, client):
        c, _ = client
        assert c.post("/api/attachments",
                      files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")}).status_code == 200
        assert c.post("/api/attachments",
                      files={"file": ("a.txt", b"hello", "text/plain")}).status_code == 200

    def test_unknown_file_404(self, client):
        c, _ = client
        assert c.get("/api/files/" + "0" * 64).status_code == 404


class TestTasks:
    def test_crud_flow(self, client):
        c, _ = client
        r = c.post("/api/tasks", json={"title": "写周报", "due_at": "2026-09-10"})
        assert r.status_code == 200
        tid = r.json()["id"]
        assert r.json()["due_at"].startswith("2026-09-10")

        r = c.get("/api/tasks")
        assert [t["id"] for t in r.json()] == [tid]

        r = c.patch(f"/api/tasks/{tid}", json={"status": "done"})
        assert r.json()["status"] == "done"
        assert c.get("/api/tasks").json() == []
        assert c.get("/api/tasks?status=done").json()[0]["id"] == tid

    def test_snooze(self, client):
        c, _ = client
        tid = c.post("/api/tasks", json={"title": "稍后处理"}).json()["id"]
        r = c.patch(f"/api/tasks/{tid}", json={"snooze_days": 1})
        assert r.json()["snoozed_until"] is not None

    def test_patch_404(self, client):
        c, _ = client
        assert c.patch("/api/tasks/none", json={"status": "done"}).status_code == 404


class TestSessions:
    def test_create_list_delete(self, client):
        c, _ = client
        sid = c.post("/api/sessions", json={"title": "测试会话"}).json()["id"]
        assert any(s["id"] == sid for s in c.get("/api/sessions").json())
        assert c.delete(f"/api/sessions/{sid}").status_code == 200
        assert all(s["id"] != sid for s in c.get("/api/sessions").json())
        assert c.delete(f"/api/sessions/{sid}").status_code == 404


class TestChatSSE:
    def test_chat_stream_events(self, client):
        c, fake = client
        fake.script = [{"content": "你好呀！[[emotion:calm]]"}]
        r = c.post("/api/chat", json={"content": "打个招呼"})
        assert r.status_code == 200
        evs = _sse_events(r.text)
        types = [e["type"] for e in evs]
        assert types[0] == "session"
        assert types[-2:] == ["emotion", "done"]
        done = evs[-1]
        assert done["content"] == "你好呀！"
        assert evs[-2]["emotion"] == "calm"

        sid = evs[0]["session_id"]
        msgs = c.get(f"/api/sessions/{sid}/messages").json()
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert msgs[1]["content"] == "你好呀！"
        assert msgs[1]["emotion"] == "calm"

    def test_chat_with_tool(self, client):
        c, fake = client
        fake.script = [
            {"content": "记下了",
             "tool_calls": [{"id": "c1", "name": "create_task",
                             "args": json.dumps({"title": "明天买猫粮"})}]},
            {"content": "建好了！[[emotion:proud]]"},
        ]
        r = c.post("/api/chat", json={"content": "记一下明天买猫粮"})
        evs = _sse_events(r.text)
        assert any(e["type"] == "tool" and e["result"]["ok"] for e in evs)
        assert len(c.get("/api/tasks").json()) == 1

    def test_chat_empty_rejected(self, client):
        c, _ = client
        assert c.post("/api/chat", json={"content": "  "}).status_code == 400


class TestMemories:
    def test_list_and_delete(self, client):
        # 通过一次对话触发后台抽取(假网关返回固定记忆), 轮询等待写入
        c, fake = client
        fake.extract_reply = '[{"content":"用户喜欢徒步","kind":"profile"}]'
        fake.merge_reply = '{"action":"add"}'
        c.post("/api/chat", json={"content": "我喜欢徒步"})

        mems = []
        for _ in range(100):
            mems = c.get("/api/memories").json()
            if mems:
                break
            time.sleep(0.05)
        assert mems, "后台抽取应最终写入记忆"
        mid = mems[0]["id"]
        assert mems[0]["content"] == "用户喜欢徒步"
        assert c.delete(f"/api/memories/{mid}").status_code == 200
        assert c.get("/api/memories").json() == []

    def test_confirm_edit_and_history(self, client):
        c, fake = client
        fake.extract_reply = '[{"content":"用户喜欢晚上工作","kind":"profile"}]'
        fake.merge_reply = '{"action":"add"}'
        c.post("/api/chat", json={"content": "我喜欢晚上工作"})
        mems = []
        for _ in range(100):
            mems = c.get("/api/memories").json()
            if mems:
                break
            time.sleep(0.05)
        mid = mems[0]["id"]
        # 确认属实: last_confirmed_at 落库, 列表回显 ✓
        assert c.post(f"/api/memories/{mid}/confirm").json()["ok"]
        row = c.get("/api/memories").json()[0]
        assert row["last_confirmed_at"] and row["confidence"] >= 0.9
        # 人工修正内容
        r = c.patch(f"/api/memories/{mid}", json={"content": "用户以前喜欢晚上工作"})
        assert r.json()["ok"]
        row = c.get("/api/memories").json()[0]
        assert row["content"] == "用户以前喜欢晚上工作"
        assert row["status"] == "corrected"  # 人工修正标记 corrected
        # 来源反查: 抽取管线已带 source_message_id → 能定位回原会话
        assert row["supersedes_id"] is None
        src = c.get(f"/api/memories/{mid}/source").json()
        assert src["ok"] and src["session_id"]
        # 存疑: 降权保留
        assert c.post(f"/api/memories/{mid}/unsure").json()["ok"]
        assert c.get("/api/memories").json()[0]["status"] == "unsure"

    def test_memory_chain_timeline(self, client):
        """取代链时间线(T27/T30): 现行记忆能展开"从首次出现到现在的全部版本"."""
        c, fake = client
        fake.extract_reply = '[{"content":"用户喜欢晚上工作","kind":"profile"}]'
        fake.merge_reply = '{"action":"add"}'
        c.post("/api/chat", json={"content": "我喜欢晚上工作"})
        mid = None
        for _ in range(100):
            mems = c.get("/api/memories").json()
            if mems:
                mid = mems[0]["id"]
                break
            time.sleep(0.05)
        assert mid
        # 偏好变迁 → supersede
        fake.extract_reply = '[{"content":"用户不再喜欢晚上工作","kind":"profile"}]'
        fake.merge_reply = f'{{"action":"supersede","target_id":"{mid}","content":"用户不再喜欢晚上工作"}}'
        c.post("/api/chat", json={"content": "我最近不喜欢晚上工作了"})
        new_id = None
        for _ in range(100):
            mems = [m for m in c.get("/api/memories").json() if m["id"] != mid]
            if mems:
                new_id = mems[0]["id"]
                break
            time.sleep(0.05)
        assert new_id
        r = c.get(f"/api/memories/{new_id}/chain").json()
        assert r["ok"] and len(r["chain"]) == 2
        old, cur = r["chain"]
        assert old["valid_until"] and not cur["valid_until"]
        assert cur["supersedes_id"] == mid
        # 单条无历史的记忆: chain 长度 1
        solo = c.get(f"/api/memories/{mid}/chain").json()  # 旧 id 也能反查整条链
        assert solo["ok"] and len(solo["chain"]) == 2

    def test_memories_limit_clamped(self, client):
        """limit 钳制: 0/负数不再变成 SQLite 的"不限量"(LIMIT -1)."""
        c, fake = client
        fake.extract_reply = '[{"content":"用户喜欢徒步","kind":"profile"}]'
        fake.merge_reply = '{"action":"add"}'
        c.post("/api/chat", json={"content": "我喜欢徒步"})
        for _ in range(100):
            if c.get("/api/memories").json():
                break
            time.sleep(0.05)
        r0 = c.get("/api/memories", params={"limit": 0}).json()
        assert len(r0) == 1  # 钳到下限 1
        r_neg = c.get("/api/memories", params={"limit": -5}).json()
        assert len(r_neg) == 1
        r_big = c.get("/api/memories", params={"limit": 99999}).json()
        assert len(r_big) == 1  # 上限 200, 正常返回不报错


def test_cache_headers_block_stale_bundles(client):
    """没有构建步骤 → 文件名不带内容哈希(js/main.js 永远是这个名字)。
    缺 Cache-Control 时浏览器按启发式新鲜度自行缓存, 改版后会出现"新 HTML + 旧模块"的
    混搭(ESM 直接报 does not provide an export), GET /api 也会被缓存成昨天的数据。"""
    c, _ = client
    for path in ("/index.html", "/js/main.js", "/style.css"):
        r = c.get(path)
        if r.status_code == 404:
            pytest.skip(f"静态目录未挂载: {path}")
        assert r.headers.get("cache-control") == "no-cache", path
    # no-cache 不是不缓存: 带 ETag 去问, 没变就该给 304
    first = c.get("/js/main.js")
    r = c.get("/js/main.js", headers={"If-None-Match": first.headers["etag"]})
    assert r.status_code == 304
    assert c.get("/api/health").headers.get("cache-control") == "no-store"


def test_tool_trace_survives_reload(client):
    """工具轨迹要落库。以前 meta 里只有 had_tools 一个布尔, 前端渲染历史时传的是空数组,
    于是"直播时能看到 Echo 建了待办, 刷新一下页面就什么都没有"。"""
    c, fake = client
    fake.script = [
        {"content": "", "tool_calls": [{"id": "c1", "name": "create_task",
                                        "args": json.dumps({"title": "买猫粮"})}]},
        {"content": "已经记下了：买猫粮"},
    ]
    r = c.post("/api/chat", json={"content": "帮我记一下：买猫粮"})
    assert r.status_code == 200
    sid = None
    for line in r.text.splitlines():
        if line.startswith("data: "):
            ev = json.loads(line[6:])
            if ev.get("type") == "session":
                sid = ev["session_id"]
    assert sid, "SSE 里没有 session 事件"
    msgs = c.get(f"/api/sessions/{sid}/messages").json()
    a = [m for m in msgs if m["role"] == "assistant"][-1]
    assert a["meta"]["had_tools"] is True
    assert [t["name"] for t in a["meta"]["tools"]] == ["create_task"]
    assert a["meta"]["tools"][0]["ok"] is True
    assert a["meta"].get("ms", 0) >= 0


# ---- 第四轮回归: 会话窗口取"最近" / 任务时间字段契约 / 事件 limit 钳制 / 聊天附件校验 ----

def test_messages_window_is_newest_500(client, tmp_path):
    """长会话必须取"最近"500 条: 升序+limit 会截走最早一批, 最近对话在 API 层失踪."""
    import asyncio
    import datetime as dt

    from echo.db import Message, build_engine, init_db, make_sessionmaker
    c, _ = client
    sid = c.post("/api/sessions", json={"title": "长会话"}).json()["id"]

    async def seed():
        engine = build_engine(tmp_path / "data" / "echo.db")
        await init_db(engine)
        sm = make_sessionmaker(engine)
        base = dt.datetime.now() - dt.timedelta(hours=1)
        async with sm() as s, s.begin():
            for i in range(505):
                s.add(Message(session_id=sid, role="user", content=f"m{i}",
                              created_at=base + dt.timedelta(seconds=i)))
        await engine.dispose()

    asyncio.run(seed())
    msgs = c.get(f"/api/sessions/{sid}/messages").json()
    assert len(msgs) == 500
    assert msgs[0]["content"] == "m5"       # 最早 5 条被挤出窗口
    assert msgs[-1]["content"] == "m504"    # 最新一条必须在场


class TestTaskTimeContract:
    def test_invalid_due_at_rejected(self, client):
        """显式给了到期时间但解析不了 → 422; 不许静默建无期任务/静默清掉已有到期."""
        c, _ = client
        assert c.post("/api/tasks", json={"title": "x", "due_at": "下周三"}).status_code == 422
        tid = c.post("/api/tasks", json={"title": "x", "due_at": "2030-09-10 09:00"}).json()["id"]
        assert c.patch(f"/api/tasks/{tid}", json={"due_at": "下周三"}).status_code == 422
        r = c.patch(f"/api/tasks/{tid}", json={"due_at": None})   # null = 清除, 仍然合法
        assert r.json()["due_at"] is None

    def test_snooze_days_bounded(self, client):
        """1e308/Infinity 会让 timedelta 直接 OverflowError → 500; 非法值必须 422."""
        c, _ = client
        tid = c.post("/api/tasks", json={"title": "x"}).json()["id"]
        assert c.patch(f"/api/tasks/{tid}", json={"snooze_days": 1e9}).status_code == 422
        assert c.patch(f"/api/tasks/{tid}", json={"snooze_days": -1}).status_code == 422
        assert c.patch(f"/api/tasks/{tid}", json={"snooze_days": 3}).status_code == 200


def test_events_limit_clamped(client):
    """负数 LIMIT 在 SQLite 里等于不限量: 与 memories 路由同规钳到 1..200."""
    c, _ = client
    for i in range(210):
        assert c.post("/api/events", json={
            "title": f"e{i}", "at": f"2030-01-0{i // 144 + 1} {i // 60 % 24:02d}:{i % 60:02d}"}).status_code == 200
    assert len(c.get("/api/events?limit=-1").json()) == 1       # 负数钳到下界 1
    assert len(c.get("/api/events?limit=1000").json()) == 200   # 超上界钳到 200


def test_chat_attachment_ids_validated(client):
    """元素必须是字符串 id: 传对象给 s.get(Attachment) 会直接 500."""
    c, _ = client
    r = c.post("/api/chat", json={"content": "看", "attachment_ids": [{"nope": 1}]})
    assert r.status_code == 422


class TestConfigSecretAndSavedModels:
    """密钥按需回显(眼睛查看) + 模型列表 saved_models 的增删持久化."""

    def test_secret_endpoint_only_whitelisted_fields(self, client):
        c, _ = client
        # 非密钥字段必须拒绝(防止这个端点变成万能配置读取口)
        assert c.get("/api/config/secret?field=llm.model").status_code == 400
        assert c.get("/api/config/secret?field=llm.nonexist").status_code == 400
        # 白名单内的字段返回原文(测试配置的 key 是 "k")
        r = c.get("/api/config/secret?field=llm.api_key")
        assert r.status_code == 200
        assert r.json() == {"value": "k"}

    def test_saved_models_roundtrip_via_put(self, client):
        c, _ = client
        r = c.put("/api/config", json={"llm": {"saved_models": ["glm-4.6", "qwen3:8b"]}})
        assert r.status_code == 200
        assert r.json()["ok"] is True
        assert "version" in r.json()  # 乐观并发版本随保存刷新
        got = c.get("/api/config").json()
        assert got["llm"]["saved_models"] == ["glm-4.6", "qwen3:8b"]
