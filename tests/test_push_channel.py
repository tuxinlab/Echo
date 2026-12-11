"""新增能力测试: /api/config 页面可编辑配置 + /ws 推送通道."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import FakeGateway, make_test_cfg
from echo.api import create_app
from echo.api import state as api_state
from echo.config import Config


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = make_test_cfg(tmp_path)
    cfg.llm.api_key = "orig-key"
    cfg._path = tmp_path / "config.yaml"  # 绕过 load_config 构造, 手动指定落盘位置
    cfg._raw = cfg.model_dump(include=set(Config.EDITABLE_SECTIONS))
    fake = FakeGateway(cfg)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: fake)
    # 测试环境屏蔽 rembg(其首次运行要下载数百 MB 模型), 走色键降级路径
    from echo.pet import avatar as pa
    from echo.pet import sheet as ps
    monkeypatch.setattr(ps, "_rembg_ok", False)
    monkeypatch.setattr(pa, "_has_rembg", lambda: False)
    app = create_app(cfg, config_path=str(tmp_path / "config.yaml"))
    with TestClient(app) as c:  # with 上下文才会跑 lifespan(state/hub 初始化)
        yield c, app, fake, cfg, tmp_path / "config.yaml"


class TestConfigApi:
    def test_get_masks_api_key(self, env):
        c, *_ = env
        d = c.get("/api/config").json()
        assert d["llm"]["api_key"] == ""
        assert d["llm"]["api_key_set"] is True
        assert d["llm"]["model"] == "test-model"
        assert "auth" not in d and "server" not in d  # 白名单外不暴露

    def test_put_updates_and_persists(self, env):
        c, app, fake, cfg, path = env
        r = c.put("/api/config", json={"llm": {"model": "glm-5.3", "api_key": ""}})
        assert r.status_code == 200
        assert r.json()["config"]["llm"]["model"] == "glm-5.3"
        # api_key 留空 = 保留原值
        assert cfg.llm.api_key == "orig-key"
        # 网关热重建
        assert fake._client is None and fake._embed_client is None
        # 持久化到 YAML
        import yaml
        saved = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert saved["llm"]["model"] == "glm-5.3"

    def test_put_can_write_api_key(self, env):
        c, app, fake, cfg, path = env
        r = c.put("/api/config", json={"llm": {"api_key": "new-secret"}})
        assert r.status_code == 200
        assert cfg.llm.api_key == "new-secret"
        assert r.json()["config"]["llm"]["api_key"] == ""  # 回显仍脱敏
        import yaml
        saved = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert saved["llm"]["api_key"] == "new-secret"

    def test_put_invalid_type_400(self, env):
        c, *_ = env
        r = c.put("/api/config", json={"llm": {"temperature": "not-a-number"}})
        assert r.status_code == 400

    def test_put_triggers_replaced(self, env):
        c, app, fake, cfg, path = env
        r = c.put("/api/config", json={"triggers": [
            {"name": "早安", "type": "daily", "time": "08:00",
             "style": "morning_brief", "enabled": True}]})
        assert r.status_code == 200
        assert len(cfg.triggers) == 1 and cfg.triggers[0].enabled is True
        import yaml
        saved = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert saved["triggers"][0]["name"] == "早安"

    def test_put_non_editable_section_ignored(self, env):
        c, app, fake, cfg, path = env
        r = c.put("/api/config", json={"auth": {"tokens": ["hack"]}})
        assert r.status_code == 200
        assert cfg.auth.tokens == []  # 白名单外不生效

    def test_persona_dnd_roundtrip(self, env):
        """桌宠免打扰时段配置往返(跨天格式也接受, 只存不校验时段合理性)."""
        c, app, fake, cfg, path = env
        r = c.put("/api/config", json={
            "persona": {"dnd_start": "23:00", "dnd_end": "08:00"}})
        assert r.status_code == 200
        assert cfg.persona.dnd_start == "23:00"
        assert cfg.persona.dnd_end == "08:00"
        assert cfg.persona.style  # style 未随部分更新丢失
        assert cfg.persona.avatar_id == ""  # avatar_id 缺省 = 保留
        import yaml
        saved = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert saved["persona"]["dnd_start"] == "23:00"

    def test_persona_pet_mode_roundtrip(self, env):
        """桌宠三模式(T51): parametric(参数猫, 默认)/builtin(内置素材)/custom(用户素材) 读写持久化."""
        c, app, fake, cfg, path = env
        assert cfg.persona.pet_mode == "parametric"  # T51: 默认参数猫
        assert cfg.persona.pet_design == ""          # 空 = 客户端取默认小黑猫
        assert cfg.persona.pet_scale == 1.0          # T52: 缩放默认 100%
        r = c.put("/api/config", json={
            "persona": {"pet_mode": "builtin", "pet_builtin": "crab-red"}})
        assert r.status_code == 200
        assert cfg.persona.pet_mode == "builtin"
        assert cfg.persona.pet_builtin == "crab-red"
        design = '{"body": "#e8933c", "pattern": "tabby", "name": "大橘"}'
        r = c.put("/api/config", json={"version": r.json()["version"],
                                        "persona": {"pet_mode": "parametric", "pet_design": design,
                                                    "pet_scale": 1.5}})
        assert r.status_code == 200
        assert cfg.persona.pet_mode == "parametric"
        assert cfg.persona.pet_design == design
        assert cfg.persona.pet_scale == 1.5          # T52: 缩放随 persona 落盘
        assert cfg.persona.pet_builtin == "crab-red"  # 部分更新不丢字段
        import yaml
        saved = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert saved["persona"]["pet_builtin"] == "crab-red"
        assert saved["persona"]["pet_design"] == design
        assert saved["persona"]["pet_scale"] == 1.5

    def test_config_rejects_unknown_fields(self, env):
        """T52 修复: 未知字段显式 400 而非静默忽略 —— 跑旧代码的后端收到新字段
        会假成功(返回 ✓ 但字段被丢), 用户看到"已保存"却毫无反应, 还以为前端坏了。
        报错让版本漂移立刻现形, 解法一句话: 重启后端。"""
        c, app, fake, cfg, path = env
        r = c.put("/api/config", json={"persona": {"pet_scale": 1.5, "pet_scale_typo": 2}})
        assert r.status_code == 400
        assert "未知字段" in r.json()["detail"]
        assert cfg.persona.pet_scale == 1.0  # 整个分区没被应用(原子拒绝)

    def test_builtin_pets_assets(self):
        """内置宠物素材完整: index.json 每项都有 sheet/pet.json/preview, 元数据合法."""
        import json

        from PIL import Image
        root = Path(__file__).resolve().parent.parent / "web" / "pets"
        index = json.loads((root / "index.json").read_text(encoding="utf-8"))
        assert len(index) >= 3  # 至少一小群
        for pet in index:
            sheet = root / pet["id"] / "sheet.webp"
            meta = json.loads((root / pet["id"] / "pet.json").read_text(encoding="utf-8"))
            assert sheet.exists() and (root / pet["id"] / "preview.webp").exists()
            w, h = meta["frame"]["w"], meta["frame"]["h"]
            assert w == h and "idle" in [a["name"] for a in meta["actions"]]
            img = Image.open(sheet)
            assert img.size[0] % w == 0 and img.size[1] % h == 0
            for a in meta["actions"]:  # 帧数不超过该行容量
                assert a["frames"] <= img.size[0] // w

    @staticmethod
    def _ball_gif(tmp_path: Path, name: str, y: int = 60):
        """合成 6 帧白底移动小球 GIF(y 控制高度模拟不同构图)."""
        from PIL import Image, ImageDraw
        frames = []
        for i in range(6):
            img = Image.new("RGB", (200, 150), (255, 255, 255))
            d = ImageDraw.Draw(img)
            x = 20 + i * 24
            d.ellipse([x, y, x + 50, y + 50], fill=(140, 175, 250))
            frames.append(img)
        gif = tmp_path / name
        frames[0].save(gif, save_all=True, append_images=frames[1:], duration=120, loop=0)
        return gif

    def test_pet_video_multi_action(self, env, tmp_path):
        """自制动态宠物: 按动作分别上传视频 → 后台合并成多行精灵表; idle 必选才生效."""
        import io

        from PIL import Image
        c, app, fake, cfg, path = env
        # 先传「互动」(click): 待机缺失 → 只保存不生效
        with open(self._ball_gif(tmp_path, "click.gif", y=70), "rb") as f:
            r = c.post("/api/pet/video",
                       files={"file": ("click.gif", f, "image/gif")},
                       data={"action": "click"})
        assert r.status_code == 200
        body = r.json()
        assert body["applied"] is False and "待机" in body["message"]
        assert cfg.persona.pet_sheet_id == ""  # 半成品不写配置
        # 再传「待机」(idle) → 合并两动作, 一次性生效
        with open(self._ball_gif(tmp_path, "idle.gif", y=60), "rb") as f:
            r = c.post("/api/pet/video",
                       files={"file": ("idle.gif", f, "image/gif")},
                       data={"action": "idle"})
        assert r.status_code == 200
        body = r.json()
        assert body["applied"] is True
        assert set(body["actions"]) == {"idle", "click"}
        assert cfg.persona.pet_sheet_id == body["sheet_id"]
        meta = json.loads(cfg.persona.pet_meta)
        assert [a["name"] for a in meta["actions"]] == ["idle", "click"]  # 固定行序
        assert meta["frame"] == {"w": 192, "h": 192}
        # 图集可访问, 布局 = 帧数*192 宽 × 动作数*192 高
        sheet = c.get(f"/api/files/{body['sheet_id']}")
        assert sheet.status_code == 200
        img = Image.open(io.BytesIO(sheet.content))
        assert img.size == (192 * max(a["frames"] for a in meta["actions"]),
                            192 * len(meta["actions"]))
        # 删除 click → 重建为单动作表
        r = c.delete("/api/pet/video", params={"action": "click"})
        assert r.status_code == 200 and r.json()["applied"] is True
        meta = json.loads(cfg.persona.pet_meta)
        assert [a["name"] for a in meta["actions"]] == ["idle"]
        # 全部清除 → 回退(配置清空)
        r = c.delete("/api/pet/video")
        assert r.status_code == 200 and r.json()["applied"] is False
        assert cfg.persona.pet_sheet_id == ""

    def test_pet_video_bad_action_and_format(self, env, tmp_path):
        c, *_ = env
        r = c.post("/api/pet/video",
                   files={"file": ("x.html", b"<script>", "text/html")},
                   data={"action": "idle"})
        assert r.status_code == 415
        with open(self._ball_gif(tmp_path, "idle.gif"), "rb") as f:
            r = c.post("/api/pet/video",
                       files={"file": ("idle.gif", f, "image/gif")},
                       data={"action": "jump"})
        assert r.status_code == 400

    def test_pet_avatar_processed(self, env):
        """静态形象: 上传白底图 → 自动抠背景+方形归一, 直接生效."""
        import io

        from PIL import Image, ImageDraw
        c, app, fake, cfg, path = env
        img = Image.new("RGB", (300, 400), (255, 255, 255))
        d = ImageDraw.Draw(img)
        d.ellipse([100, 150, 220, 270], fill=(140, 175, 250))  # "宠物"
        buf = io.BytesIO()
        img.save(buf, "PNG")
        buf.seek(0)
        r = c.post("/api/pet/avatar",
                   files={"file": ("dog.png", buf, "image/png")})
        assert r.status_code == 200
        aid = r.json()["id"]
        assert cfg.persona.avatar_id == aid
        # 处理结果: 512 方形、背景透明、主体不透明
        sheet = c.get(f"/api/files/{aid}")
        out = Image.open(io.BytesIO(sheet.content)).convert("RGBA")
        assert out.size == (512, 512)
        assert out.getpixel((2, 2))[3] == 0            # 背景已抠
        assert out.getpixel((256, 400))[3] == 255      # 底部中心是主体
        # 桌宠窗口会收到的广播(经 hub)
        assert app.state.hub.count >= 0  # 广播链路存在即可, 详细广播已有独立测试

    def test_pet_avatar_bad_format(self, env):
        c, *_ = env
        r = c.post("/api/pet/avatar",
                   files={"file": ("x.gif", b"GIF89a", "image/gif")})
        assert r.status_code == 415


class TestWebSocket:
    def test_hello_and_broadcast(self, env):
        c, app, fake, cfg, path = env
        with c.websocket_connect("/ws") as ws:
            hello = json.loads(ws.receive_text())
            assert hello["type"] == "hello"
            # 服务端广播(经 app 自身事件循环) → 客户端收到
            c.portal.call(app.state.hub.broadcast,
                          {"type": "trigger", "name": "早安", "content": "皇上早"})
            ev = json.loads(ws.receive_text())
            assert ev["type"] == "trigger" and ev["name"] == "早安"

    def test_auth_required_when_tokens_set(self, tmp_path, monkeypatch):
        cfg = make_test_cfg(tmp_path)
        cfg.auth.tokens = ["secret"]
        fake = FakeGateway(cfg)
        monkeypatch.setattr(api_state, "LLMGateway", lambda c: fake)
        with TestClient(create_app(cfg)) as c:
            # 无令牌 → 服务端直接关闭(4401)
            with pytest.raises(Exception):  # noqa: B017  starlette 抛 WebSocketDisconnect 泛型
                with c.websocket_connect("/ws"):
                    pass
            # 带令牌 → hello
            with c.websocket_connect("/ws?token=secret") as ws:
                assert json.loads(ws.receive_text())["type"] == "hello"


def _recv_json(ws, timeout: float = 3.0) -> dict:
    """带超时收一帧: 变更广播没到时要让测试失败, 而不是整个套件挂在 receive 上."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(1) as ex:
        return json.loads(ex.submit(ws.receive_text).result(timeout=timeout))


class TestDataChangeFeed:
    """表写入提交 → WS {"type":"change","kinds":[...]}(T44).
    界面的实时刷新全靠这一条, 所以把各类写入路径和"不该发"的情况都钉住."""

    def test_http_write_reaches_ws_clients(self, env):
        """端到端: 另一个入口(手机分享/别的窗口/快捷指令)写了数据, 在线客户端立刻收到."""
        c, app, fake, cfg, path = env
        with c.websocket_connect("/ws") as ws:
            assert json.loads(ws.receive_text())["type"] == "hello"
            r = c.post("/api/tasks", json={"title": "广播测试"})
            assert r.status_code == 200
            ev = _recv_json(ws)
            assert ev["type"] == "change" and "tasks" in ev["kinds"]
            # 待办没有 DELETE(按设计只改状态): PATCH 也要广播, 手机/其它端的改动全走这条
            tid = r.json()["id"]
            assert c.patch(f"/api/tasks/{tid}", json={"status": "done"}).status_code == 200
            ev = _recv_json(ws)
            assert ev["type"] == "change" and "tasks" in ev["kinds"]

    def test_chat_message_marks_sessions_changed(self, env):
        c, app, fake, cfg, path = env
        with c.websocket_connect("/ws") as ws:
            assert json.loads(ws.receive_text())["type"] == "hello"
            c.post("/api/chat", json={"content": "你好"})
            seen = []
            for _ in range(6):   # 一轮对话会连发几帧(消息/会话时间戳/后台抽取), 收到 sessions 为止
                ev = _recv_json(ws)
                seen.append(ev)
                if ev["type"] == "change" and "sessions" in ev["kinds"]:
                    break
            assert any(e["type"] == "change" and "sessions" in e["kinds"] for e in seen), seen


async def test_change_feed_only_reports_committed_watched_writes(tmp_path):
    """直接驱动 ChangeFeed, 钉住语义: 只读/回滚/无关表不发; ORM flush 与 Core 批量写都算;
    相邻提交并成一次; 回滚留下的账不带到下一个事务; 没人在线就不广播."""
    import asyncio

    from sqlalchemy import select, update

    from echo.api.changes import ChangeFeed
    from echo.db import Message, Session_, Task, build_engine, init_db, make_sessionmaker

    class Recorder:
        count = 1

        def __init__(self):
            self.events: list[dict] = []

        async def broadcast(self, ev: dict) -> int:
            self.events.append(ev)
            return 1

    class _Boom(Exception):
        pass

    hub = Recorder()
    feed = ChangeFeed(hub, coalesce=0.05)
    engine = build_engine(tmp_path / "feed.db")
    await init_db(engine)
    feed.install(engine)
    sm = make_sessionmaker(engine)

    async def settle():                 # 比合并窗口长, 到点该发的都发完
        await asyncio.sleep(0.2)

    try:
        async with sm() as s:                       # 只读事务
            await s.execute(select(Task))
        await settle()
        assert hub.events == [], "只读不该广播"

        with pytest.raises(_Boom):                  # 写了但回滚
            async with sm() as s, s.begin():
                s.add(Task(title="回滚的"))
                await s.flush()
                raise _Boom
        async with sm() as s, s.begin():            # 紧接着的同连接只读事务
            await s.execute(select(Task))
        await settle()
        assert hub.events == [], "回滚的事务(及其残留)不该广播"

        async with sm() as s, s.begin():            # ORM flush
            s.add(Task(title="t1"))
        async with sm() as s, s.begin():            # Core 批量写: 不走 ORM flush 的那条路
            await s.execute(update(Task).values(priority=1))
            await s.execute(update(Session_).values(summary="x"))
        await settle()
        assert hub.events == [{"type": "change", "kinds": ["sessions", "tasks"]}], \
            "相邻的两笔提交应并成一次广播, 且 Core 批量写也算数"

        async with sm() as s, s.begin():            # 新消息 → 会话列表要跟着动
            sess = Session_(title="会话")
            s.add(sess)
            await s.flush()
            s.add(Message(session_id=sess.id, role="user", content="hi"))
        await settle()
        assert hub.events[-1] == {"type": "change", "kinds": ["sessions"]}

        hub.count = 0                               # 没有客户端在线
        async with sm() as s, s.begin():
            s.add(Task(title="没人听"))
        await settle()
        assert len(hub.events) == 2, "没人在线就不必广播"
    finally:
        await feed.close()
        await engine.dispose()


async def test_hub_broadcast_timeout_drops_stalled_connection():
    """半死连接(send 永不返回)不能卡死调度循环: 广播限时, 超时连接摘除."""
    import asyncio

    from echo.api import ws as ws_mod
    from echo.api.ws import Hub

    class StalledWS:
        async def send_text(self, _):
            await asyncio.sleep(10)   # 模拟移动端切后台后的半死连接

    class GoodWS:
        def __init__(self):
            self.got = None

        async def send_text(self, s):
            self.got = s

    hub = Hub()
    good, stalled = GoodWS(), StalledWS()
    hub._conns.update({good, stalled})
    monkey_timeout = ws_mod.SEND_TIMEOUT
    ws_mod.SEND_TIMEOUT = 0.01
    try:
        sent = await hub.broadcast({"type": "trigger", "name": "x", "content": "y"})
    finally:
        ws_mod.SEND_TIMEOUT = monkey_timeout
    assert sent == 1 and good.got is not None
    assert hub.count == 1, "卡死的连接必须被摘除, 否则 hub.count 虚高、webpush 兜底永不触发"


async def test_push_4xx_hint_points_at_config(caplog, monkeypatch):
    """bark 4xx 是配置问题(占位 key/url), 日志要给得出路, 不让用户对着一句 400 干瞪眼."""
    import httpx

    from echo.config import PushCfg
    from echo.services.push import send_push

    cfg = PushCfg(provider="bark", bark_url="https://api.day.app/x", bark_key="secret-bark")

    class FakeClient:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kw):
            req = httpx.Request("POST", url)
            return httpx.Response(400, request=req)   # raise_for_status → HTTPStatusError(带 .response)

    monkeypatch.setattr("echo.services.push.httpx.AsyncClient", FakeClient)
    with caplog.at_level("WARNING", logger="echo.push"):
        ok, hint = await send_push(cfg, "标题", "正文")
    assert ok is False and "4xx" in hint and "bark_url/bark_key" in hint
    assert "4xx" in caplog.text and "bark_url/bark_key" in caplog.text

    # 非 HTTP 错误(网络不通)不该给出配置指引
    class DeadClient(FakeClient):
        async def post(self, url, **kw):
            raise OSError("network unreachable")

    monkeypatch.setattr("echo.services.push.httpx.AsyncClient", DeadClient)
    caplog.clear()
    with caplog.at_level("WARNING", logger="echo.push"):
        ok, hint = await send_push(cfg, "标题", "正文")
    assert ok is False and "network unreachable" in hint and "4xx" not in hint
    assert "network unreachable" in caplog.text and "4xx" not in caplog.text


async def test_push_success_returns_ok_tuple(monkeypatch):
    """200 时返回 (True, "") —— 送达账本(T61)靠它区分成功与失败."""
    import httpx

    from echo.config import PushCfg
    from echo.services.push import send_push

    cfg = PushCfg(provider="bark", bark_url="https://api.day.app", bark_key="real-key")

    class FakeClient:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kw):
            req = httpx.Request("POST", url)
            return httpx.Response(200, request=req)

    monkeypatch.setattr("echo.services.push.httpx.AsyncClient", FakeClient)
    ok, hint = await send_push(cfg, "标题", "正文")
    assert ok is True and hint == ""
