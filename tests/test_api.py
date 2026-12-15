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

    def test_rename(self, client):
        c, _ = client
        sid = c.post("/api/sessions", json={"title": "旧名字"}).json()["id"]
        r = c.patch(f"/api/sessions/{sid}", json={"title": "  新\n名字  "})
        assert r.status_code == 200 and r.json()["title"] == "新 名字"
        assert next(s for s in c.get("/api/sessions").json() if s["id"] == sid)["title"] == "新 名字"
        assert c.patch(f"/api/sessions/{sid}", json={"title": "   "}).status_code == 400
        assert c.patch(f"/api/sessions/{sid}", json={"title": "x" * 121}).status_code == 422
        assert c.patch("/api/sessions/none", json={"title": "x"}).status_code == 404

    def test_rename_keeps_position(self, client, tmp_path):
        """改个名字不该把会话顶到"最近"的最前面(T47): updated_at 带 onupdate, 必须显式钉住."""
        import asyncio
        import datetime as dt

        from sqlalchemy import update

        from echo.db import Session_, build_engine, make_sessionmaker

        c, _ = client
        old = c.post("/api/sessions", json={"title": "年初的会话"}).json()["id"]
        new = c.post("/api/sessions", json={"title": "刚才的会话"}).json()["id"]

        async def backdate():
            engine = build_engine(tmp_path / "data" / "echo.db")
            sm = make_sessionmaker(engine)
            async with sm() as s, s.begin():
                await s.execute(update(Session_).where(Session_.id == old)
                                .values(updated_at=dt.datetime(2026, 1, 1, 8, 0, 0)))
            await engine.dispose()

        asyncio.run(backdate())
        assert [s["id"] for s in c.get("/api/sessions").json()[:2]] == [new, old]
        assert c.patch(f"/api/sessions/{old}", json={"title": "改过名"}).status_code == 200
        rows = c.get("/api/sessions").json()
        assert [s["id"] for s in rows[:2]] == [new, old], "重命名不该改变会话在列表里的位置"
        assert rows[1]["updated_at"] == "2026-01-01T08:00:00"


class TestReminders:
    """提醒账本的可见入口(T48): 右侧面板「提醒」页签的数据源."""

    def test_lists_only_trigger_messages_with_linked_tasks(self, client, tmp_path):
        import asyncio

        from echo.db import Message, build_engine, make_sessionmaker
        from echo.services.triggers import _write_inbox, ensure_inbox

        c, _ = client
        tid = c.post("/api/tasks", json={"title": "起身去接杯水"}).json()["id"]

        async def seed():
            engine = build_engine(tmp_path / "data" / "echo.db")
            sm = make_sessionmaker(engine)
            await _write_inbox(sm, "该接水了", {"trigger": "task_due", "level": "p0",
                                               "reason": "1 条待办临期/逾期: 起身去接杯水",
                                               "task_ids": [tid]})
            await _write_inbox(sm, "第二条", {"trigger": "event_due", "level": "p0",
                                               "reason": "1 条今日事件", "event_ids": []})
            # 手机分享也落在这本账里: 不是提醒, 不该出现在列表里
            inbox = await ensure_inbox(sm)
            async with sm() as s, s.begin():
                s.add(Message(session_id=inbox.id, role="user", content="手机分享来的截图", meta=None))
            await engine.dispose()

        asyncio.run(seed())
        rows = c.get("/api/reminders").json()
        assert [r["content"] for r in rows] == ["第二条", "该接水了"], "按时间倒序, 且不含非提醒消息"
        first = rows[1]
        assert first["trigger"] == "task_due" and first["level"] == "p0"
        assert first["reason"] == "1 条待办临期/逾期: 起身去接杯水"
        assert first["tasks"] == [{"id": tid, "title": "起身去接杯水", "status": "open", "due_at": None}]
        assert first["events"] == [] and first["memory_id"] is None
        assert rows[0]["events"] == []


class TestInboxSessionHidden:
    """主动提醒的投递会话(T43): 只作落库记录, 不以会话身份出现在列表里."""

    def test_inbox_not_listed_but_kept(self, client, tmp_path):
        import asyncio

        from sqlalchemy import func, select

        from echo.db import Message, Session_, build_engine, init_db, make_sessionmaker
        from echo.services.triggers import _write_inbox

        c, _ = client

        async def write_and_inspect():
            engine = build_engine(tmp_path / "data" / "echo.db")
            await init_db(engine)
            sm = make_sessionmaker(engine)
            # 写两次: 第二次必须复用同一条 inbox 会话, 而不是每次提醒开一个新会话
            await _write_inbox(sm, "该喝水了", {"trigger": "x"})
            await _write_inbox(sm, "该起身了", {"trigger": "y"})
            async with sm() as s:
                inboxes = (await s.execute(
                    select(Session_).where(Session_.kind == "inbox"))).scalars().all()
                assert len(inboxes) == 1, "两次投递应共用同一条 inbox 会话"
                n = (await s.execute(
                    select(func.count()).select_from(Message)
                    .where(Message.session_id == inboxes[0].id))).scalar()
                inbox_id = inboxes[0].id
            await engine.dispose()
            return inbox_id, n

        inbox_id, n = asyncio.run(write_and_inspect())
        assert all(s["title"] != "Echo 提醒" for s in c.get("/api/sessions").json()), \
            "提醒会话不该出现在会话列表"
        assert n == 2, "两条提醒都应落库(记录不丢)"
        # 数据还在: 知道 id 仍可读, 只是列表不展示
        # (两条提醒同秒落库, 顺序由随机 id 决胜, 所以按集合断言)
        msgs = c.get(f"/api/sessions/{inbox_id}/messages").json()
        assert len(msgs) == 2 and {m["content"] for m in msgs} == {"该喝水了", "该起身了"}

    def test_inbox_endpoint_same_ledger_as_reminders(self, client, tmp_path):
        """手机投递入口(T43): /api/sessions/inbox 定位的就是提醒那条 inbox 会话."""
        import asyncio

        from echo.db import build_engine, init_db, make_sessionmaker
        from echo.services.triggers import _write_inbox

        c, _ = client
        first = c.get("/api/sessions/inbox").json()
        assert first["id"]
        # 提醒落库与手机投递入口必须是同一条会话, 不能各开一本账
        async def write():
            engine = build_engine(tmp_path / "data" / "echo.db")
            await init_db(engine)
            sm = make_sessionmaker(engine)
            await _write_inbox(sm, "到点该交周报了", {"trigger": "task_due"})
            await engine.dispose()

        asyncio.run(write())
        second = c.get("/api/sessions/inbox").json()
        assert second["id"] == first["id"], "投递入口与提醒应共用同一条 inbox 会话"
        msgs = c.get(f"/api/sessions/{first['id']}/messages").json()
        assert any(m["content"] == "到点该交周报了" for m in msgs)
        assert all(s["id"] != first["id"] for s in c.get("/api/sessions").json())

    def test_legacy_inbox_row_relabeled_by_migration(self, tmp_path):
        """v9 迁移: 存量按标题回标 kind=inbox, 升级后的老库同样不再展示."""
        import asyncio

        from sqlalchemy import select
        from sqlalchemy import text as sqltext

        from echo.db import Session_, build_engine, init_db, make_sessionmaker

        async def seed():
            engine = build_engine(tmp_path / "legacy.db")
            async with engine.begin() as conn:
                await conn.execute(sqltext(
                    "CREATE TABLE sessions (id VARCHAR(36) PRIMARY KEY, title VARCHAR(128),"
                    " summary TEXT DEFAULT '', created_at DATETIME, updated_at DATETIME)"))
                await conn.execute(sqltext(
                    "INSERT INTO sessions (id, title, created_at, updated_at) VALUES"
                    " ('s1', 'Echo 提醒', '2026-01-01', '2026-01-02'),"
                    " ('s2', '普通聊天', '2026-01-01', '2026-01-03')"))
            return engine

        engine = asyncio.run(seed())
        asyncio.run(init_db(engine))   # user_version=0 → create_all 后补跑全部迁移含 v9
        sm = make_sessionmaker(engine)

        async def kinds():
            async with sm() as s:
                rows = (await s.execute(select(Session_))).scalars().all()
            return {r.id: r.kind for r in rows}

        kinds = asyncio.run(kinds())
        assert kinds == {"s1": "inbox", "s2": "chat"}
        asyncio.run(engine.dispose())


class TestMessagePaging:
    """历史分页游标(T43): before_at+before_id 往前翻页, 不重不漏."""

    @staticmethod
    def _seed(client, tmp_path, n):
        import asyncio
        import datetime as dt

        from echo.db import Message, build_engine, init_db, make_sessionmaker
        c, _ = client
        sid = c.post("/api/sessions", json={"title": "翻页会话"}).json()["id"]

        async def seed():
            engine = build_engine(tmp_path / "data" / "echo.db")
            await init_db(engine)
            sm = make_sessionmaker(engine)
            # 去微秒: 与 db.now 同精度; base 原样返回给断言 —— 两处各自 now()
            # 会差几毫秒, 跨秒边界时簇对位就会 flake, 必须共用同一个 base
            base = (dt.datetime.now() - dt.timedelta(hours=2)).replace(microsecond=0)
            async with sm() as s, s.begin():
                for i in range(n):
                    # 每 3 条挤同一秒: created_at 只精确到秒, 页边界落在同秒簇里时
                    # 游标必须靠 id 决胜, 否则会漏消息/重消息
                    ts = base + dt.timedelta(seconds=i // 3)
                    s.add(Message(session_id=sid, role="user", content=f"m{i}",
                                  created_at=ts))
            await engine.dispose()
            return base

        base = asyncio.run(seed())
        return sid, base

    def test_paging_covers_all_without_overlap(self, client, tmp_path):
        import datetime as dt
        c, _ = client
        sid, base = self._seed(client, tmp_path, 150)
        seen: list[dict] = []
        pages: list[list[dict]] = []
        cursor = None
        for _ in range(4):   # 150/60 → 3 页, 第 4 轮应空(防死循环)
            url = f"/api/sessions/{sid}/messages?limit=60"
            if cursor:
                url += f"&before_at={cursor[0]}&before_id={cursor[1]}"
            page = c.get(url).json()
            assert page, "中途不该出现空页(有漏)"
            # 页内升序(同秒簇内顺序由 id 决胜); 页与页之间游标严格衔接, 拼接处必为降
            assert all(page[i]["created_at"] <= page[i + 1]["created_at"]
                       for i in range(len(page) - 1))
            seen.extend(page)
            pages.append(page)
            if len(page) < 60:
                break
            cursor = (page[0]["created_at"], page[0]["id"])
        assert len(seen) == 150, f"翻页覆盖应不多不少, 实际 {len(seen)}"
        # 同秒簇对集合断言: 长度管"不多不少", 簇集合管"每秒恰好那三条"
        groups: dict[str, set] = {}
        for m in seen:
            groups.setdefault(m["created_at"], set()).add(m["content"])
        for k in range(50):
            ts = (base + dt.timedelta(seconds=k)).isoformat()
            assert groups.get(ts) == {f"m{3 * k}", f"m{3 * k + 1}", f"m{3 * k + 2}"}, \
                f"第 {k} 秒簇应恰好含 m{3 * k}..m{3 * k + 2}"
        assert c.get(f"/api/sessions/{sid}/messages?limit=60&before_at=not-a-time").status_code == 422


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
        # session 事件带标题(新建=正文截断, 续聊=会话现有标题): 前端标题栏靠它同步
        assert evs[0]["title"] == "打个招呼"
        msgs = c.get(f"/api/sessions/{sid}/messages").json()
        assert [m["role"] for m in msgs] == ["user", "assistant"]
        assert msgs[1]["content"] == "你好呀！"
        assert msgs[1]["emotion"] == "calm"

        # 续聊同一会话: 事件里的标题应是落库的会话标题, 不随新消息变
        fake.script = [{"content": "好"}]
        r2 = c.post("/api/chat", json={"session_id": sid, "content": "再说一句"})
        evs2 = _sse_events(r2.text)
        assert evs2[0]["session_id"] == sid
        assert evs2[0]["title"] == "打个招呼"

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

    def test_chat_broadcasts_agent_status(self, client, monkeypatch):
        """T49: 相位变化才广播 agent_status(thinking→tool→idle), 桌宠演出靠它.

        广播是 fire-and-forget 任务, 用 threading.Event 等 idle 落地 —— 同一轮询上
        任务按创建顺序执行, idle 到了前面的相位必然已记录。"""
        import threading

        c, fake = client
        fake.script = [
            {"content": "记下了",
             "tool_calls": [{"id": "c1", "name": "create_task",
                             "args": json.dumps({"title": "明天买猫粮"})}]},
            {"content": "建好了"},
        ]
        st = c.app.state.st
        rec: list[dict] = []
        idle_seen = threading.Event()
        orig = st.hub.broadcast

        async def spy(event):
            if event.get("type") == "agent_status":
                rec.append(event)
                if event["phase"] == "idle":
                    idle_seen.set()
            return await orig(event)

        monkeypatch.setattr(st.hub, "broadcast", spy)
        r = c.post("/api/chat", json={"content": "记一下明天买猫粮"})
        assert r.status_code == 200
        assert idle_seen.wait(timeout=5), f"没等到 idle 广播: {rec}"
        phases = [(e["phase"], e["name"]) for e in rec]
        # 真实节奏: 思考 → 用工具 → 工具跑完模型继续思考 → 收工;
        # 相位变化才广播(连续 thinking 不重复), 工具名随 tool 相位带上
        assert phases == [
            ("thinking", ""), ("tool", "create_task"), ("thinking", ""), ("idle", ""),
        ]

    def test_agent_phase_mapping(self):
        """T49: SSE 事件 → 桌宠相位的映射规则(loop 协议之外的新增, 单测钉死)."""
        from echo.api.routes.chat import _agent_phase
        assert _agent_phase({"type": "delta", "text": "x"}) == ("thinking", "")
        assert _agent_phase({"type": "status", "text": "正在读取链接…"}) == ("thinking", "")
        assert _agent_phase({"type": "emotion", "emotion": "calm"}) == ("thinking", "")
        assert _agent_phase({"type": "tool", "name": "agent_recall"}) == ("tool", "agent_recall")
        assert _agent_phase({"type": "final", "content": "好"}) == ("idle", "")
        assert _agent_phase({"type": "done"}) == ("idle", "")
        assert _agent_phase({"type": "error", "message": "x"}) == ("idle", "")
        assert _agent_phase({"type": "session", "session_id": "s"}) is None  # 会话事件不算干活


class TestLLMErrorWording:
    """上游报错要翻成人话: SDK 会把整个错误对象原样串过来, 直接摆到界面上就是一屏 JSON."""

    def test_status_codes_become_actionable_text(self):
        from echo.api.routes.system import friendly_llm_error
        cases = {
            "Error code: 401 - {'error': {'code': '401', 'message': 'Authentication Fails'}}": "API Key",
            "Error code: 404 - {'error': {'code': '404', 'message': 'model not found'}}": "接口地址",
            "Error code: 429 - {'error': {'code': '429', 'message': 'rate limited'}}": "额度",
        }
        for raw, want in cases.items():
            msg = friendly_llm_error(Exception(raw))
            assert want in msg, f"{raw} → {msg}"
            assert "'error'" not in msg and '{"' not in msg, f"原始 JSON 不该出现在界面上: {msg}"

    def test_network_failures_are_named(self):
        from echo.api.routes.system import friendly_llm_error
        assert "超时" in friendly_llm_error(Exception("Request timed out"))
        assert "连不上" in friendly_llm_error(Exception("Connection error"))

    def test_probe_returns_readable_error(self, client):
        c, _ = client
        r = c.post("/api/llm/providers/nope/test", json={"base_url": "http://127.0.0.1:1/v1",
                                                        "model": "m", "api_key": "k"})
        body = r.json()
        assert body["ok"] is False
        assert len(body["error"]) <= 200, "错误文案不该把整屏 JSON 塞进来"


class TestSettingsEndpoint:
    """设置页「运行状态」的数据源。"""

    def test_returns_expected_shape(self, client):
        c, _ = client
        r = c.get("/api/settings")
        # 这里以前 500 过: embedding_ready 是 Config 上的属性, 路由却从 AppState 上取
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["version"]
        assert b["llm"]["configured"] is True
        assert "configured" in b["embedding"], "向量检索要给出「真的能用」的判定(名字有值不算)"
        assert set(b["counts"]) == {"messages", "memories", "open_tasks"}
        assert isinstance(b["memory_kinds"], dict), "记忆按类型的分布要一并给出"
        assert isinstance(b["usage"], dict)

    def test_memory_kinds_sum_matches_total(self, client):
        c, _ = client
        c.post("/api/chat", json={"content": "我喜欢徒步"})
        b = c.get("/api/settings").json()
        assert sum(b["memory_kinds"].values()) == b["counts"]["memories"]

    @pytest.mark.parametrize("emb_key, llm_key, llm_base, expected", [
        ("", "", "https://open.bigmodel.cn/api/paas/v4", False),  # 默认模板: 有名字没 Key
        ("emb-k", "", "https://open.bigmodel.cn/api/paas/v4", True),   # 自己的 Key
        ("", "llm-k", "https://open.bigmodel.cn/api/paas/v4", True),   # 复用主模型 Key
        ("", "", "http://127.0.0.1:11434/v1", True),                   # 本机端点免钥
    ])
    def test_embedding_configured_requires_usable_endpoint(
            self, tmp_path, monkeypatch, emb_key, llm_key, llm_base, expected):
        """第一次部署的模板(enabled + 模型名, 但没有 Key)不许在状态面板打 ✓。
        configured 与网关 embed_client 的 key 解析一致:
        embedding.api_key or llm.api_key or 本机端点免钥。"""
        from echo.config import EmbedCfg, LLMCfg
        cfg = make_test_cfg(
            tmp_path,
            llm=LLMCfg(base_url=llm_base, api_key=llm_key, model="m"),
            embedding=EmbedCfg(enabled=True, model="embedding-3", api_key=emb_key))
        fake = FakeGateway(cfg)
        monkeypatch.setattr(api_state, "LLMGateway", lambda c: fake)
        with TestClient(create_app(cfg)) as c:
            b = c.get("/api/settings").json()
        assert b["embedding"]["enabled"] is True, "名字与开关仍如实回报"
        assert b["embedding"]["configured"] is expected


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
