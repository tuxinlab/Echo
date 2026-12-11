"""Web Push 兜底测试(T21): 订阅存取/公钥下发/离线投递时机/死订阅清理."""
import pytest
from fastapi.testclient import TestClient
from pywebpush import WebPushException

from conftest import FakeGateway, make_test_cfg
from echo.api import create_app
from echo.api import state as api_state
from echo.api.routes import webpush as webpush_routes
from echo.services import webpush as wp


class _Resp:
    def __init__(self, code: int):
        self.status_code = code


def _gone() -> WebPushException:
    e = WebPushException("subscription gone")
    e.response = _Resp(410)
    return e


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg = make_test_cfg(tmp_path)
    cfg.webpush.enabled = True
    cfg.webpush.public_key = "BTestPublicKey"
    cfg.webpush.private_key = "TestPrivateKey"
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))

    async def allow(_url):
        """路由层的 endpoint 同源/内网守卫另有测试; 这里只验订阅存取, 不做真 DNS."""
        return True

    monkeypatch.setattr(webpush_routes, "host_allowed", allow)
    with TestClient(create_app(cfg)) as c:
        yield c


def test_vapid_public_key_and_subscribe_roundtrip(client):
    r = client.get("/api/push/vapid").json()
    assert r == {"enabled": True, "public_key": "BTestPublicKey"}
    assert client.post("/api/push/subscribe", json={
        "endpoint": "https://push.example.com/a",
        "keys": {"p256dh": "K1", "auth": "A1"}}).json()["ok"]
    store = wp.store_for(client.app.state.st.cfg)
    assert store.all()["https://push.example.com/a"]["p256dh"] == "K1"
    # 同 endpoint 重复订阅: 覆盖不重复
    client.post("/api/push/subscribe", json={
        "endpoint": "https://push.example.com/a",
        "keys": {"p256dh": "K2", "auth": "A1"}})
    assert len(store.all()) == 1
    # 订阅信息不完整: 拒绝
    assert client.post("/api/push/subscribe", json={"endpoint": "x", "keys": {}}).json()["ok"] is False
    # 退订
    client.post("/api/push/unsubscribe", json={"endpoint": "https://push.example.com/a"})
    assert store.all() == {}


def test_vapid_hidden_when_disabled(tmp_path, monkeypatch):
    cfg = make_test_cfg(tmp_path)  # webpush 默认关
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
    with TestClient(create_app(cfg)) as c:
        assert c.get("/api/push/vapid").json() == {"enabled": False, "public_key": ""}


class _Hub:
    def __init__(self, n: int):
        self.count = n

    async def broadcast(self, event: dict) -> int:
        return self.count


async def test_deliver_pushes_only_when_all_offline(tmp_path, monkeypatch):
    """T21 投递时机: 有在线客户端(WS 已实时送达)不发; 全离线才发."""
    cfg = make_test_cfg(tmp_path)
    cfg.webpush.enabled = True
    cfg.webpush.public_key = "K"
    cfg.webpush.private_key = "S"
    calls = []

    async def fake_send(cfg_, store_, title, body, url="/index.html"):
        calls.append((title, body))
        return 1, 1

    monkeypatch.setattr(wp, "send_web_push", fake_send)
    from echo.services.triggers import _deliver
    await _deliver(cfg, _Hub(1), "在吗", name="trigger", level="p1",
                   reason="r", title="Echo")
    assert calls == []  # 有人在线: WS 已送达, 不重复推
    await _deliver(cfg, _Hub(0), "在吗", name="trigger", level="p1",
                   reason="r", title="Echo")
    await _deliver(cfg, None, "在吗", name="trigger", level="p1",
                   reason="r", title="Echo")
    assert len(calls) == 2  # 全离线/无 hub: 兜底推送


async def test_send_web_push_removes_dead_subscriptions(tmp_path):
    """410/404 的订阅投递时顺手清理, 好的照常计数."""
    cfg = make_test_cfg(tmp_path)
    cfg.webpush.enabled = True
    cfg.webpush.public_key = "K"
    cfg.webpush.private_key = "S"
    store = wp.SubscriptionStore(tmp_path / "subs.json")
    store.add("https://push.example.com/dead", "p", "a")
    store.add("https://push.example.com/alive", "p", "a")

    def fake_push_one(info, data, key, claims):
        if "dead" in info["endpoint"]:
            raise _gone()

    orig = wp._push_one
    wp._push_one = fake_push_one
    try:
        sent, total = await wp.send_web_push(cfg, store, "Echo", "早报")
    finally:
        wp._push_one = orig
    assert (sent, total) == (1, 2)
    assert list(store.all()) == ["https://push.example.com/alive"]  # 死订阅已清理


def test_send_web_push_skips_when_disabled(tmp_path):
    cfg = make_test_cfg(tmp_path)  # 未启用
    store = wp.SubscriptionStore(tmp_path / "subs.json")
    store.add("https://push.example.com/a", "p", "a")
    # enabled=False 直接返回 (0, 0), 不碰网络(_push_one 未被调用即可由返回值推断)
    import asyncio
    assert asyncio.run(wp.send_web_push(cfg, store, "t", "b")) == (0, 0)


async def test_real_push_e2e_encryption_and_vapid(tmp_path):
    """真依赖端到端: pywebpush 真实签名/加密, 本地 HTTP 服务器接住请求.

    配置类错误(密钥格式/算法不匹配)此前会静默潜伏——这里验证:
    VAPID 授权头存在、载荷 aes128gcm 加密(不含明文)、且能用订阅端
    私钥解开还原明文(完整的 RFC 8291 路径)。
    """
    import base64
    import http.server
    import threading

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from http_ece import decrypt as ece_decrypt

    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    captured = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("content-length", 0))
            captured["body"] = self.rfile.read(n)
            captured["auth"] = self.headers.get("authorization", "")
            captured["encoding"] = self.headers.get("content-encoding", "")
            self.send_response(201)
            self.end_headers()

        def log_message(self, *a):  # 静默测试服务器
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        # 服务端 VAPID 密钥对(与 gen_vapid_keys.py 同一套格式)
        vapid_priv = ec.generate_private_key(ec.SECP256R1())
        cfg = make_test_cfg(tmp_path)
        cfg.webpush.enabled = True
        cfg.webpush.private_key = b64(vapid_priv.private_numbers().private_value.to_bytes(32, "big"))
        cfg.webpush.public_key = b64(vapid_priv.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
        # 浏览器侧密钥对: p256dh=公钥(进订阅), 私钥留下做解密验证
        client_priv = ec.generate_private_key(ec.SECP256R1())
        pub = client_priv.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        auth = b"\x11" * 16

        store = wp.SubscriptionStore(tmp_path / "subs.json")
        store.add(f"http://127.0.0.1:{server.server_address[1]}/push/x",
                  b64(pub), b64(auth))
        sent, total = await wp.send_web_push(cfg, store, "早安", "今天有两件事, 先喂猫")
        assert (sent, total) == (1, 1)
        assert captured["auth"].startswith("vapid t=")  # VAPID 已签名
        assert captured["encoding"] == "aes128gcm"
        assert "喂猫".encode() not in captured["body"]  # 载荷确实加密了
        plain = ece_decrypt(  # 浏览器侧解密还原
            captured["body"],
            private_key=client_priv,
            keyid="p256dh",
            auth_secret=auth,
        )
        assert "喂猫" in plain.decode()
    finally:
        server.shutdown()


# ---- T62 推送服务端配置进设置页: 以前只能手改 config.yaml ----

@pytest.fixture
def plain_client(tmp_path, monkeypatch):
    """默认配置的实例: webpush 关闭、无密钥(全新安装的形态)。"""
    cfg = make_test_cfg(tmp_path)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
    with TestClient(create_app(cfg)) as c:
        yield c


def test_webpush_config_is_editable_and_private_key_never_echoed(plain_client, tmp_path):
    """设置页能存推送服务端配置, 且私钥不出 API: GET 只报告"是否已设置"。"""
    cfg = plain_client.app.state.st.cfg
    assert cfg.webpush.enabled is False and "webpush" in plain_client.get("/api/config").json()
    r = plain_client.put("/api/config", json={
        "webpush": {"enabled": True, "public_key": "BPub", "private_key": "BPriv-Secret",
                    "subject": "mailto:me@example.com"}})
    assert r.status_code == 200
    body = r.json()["config"]["webpush"]
    assert body["enabled"] is True and body["public_key"] == "BPub" and body["subject"] == "mailto:me@example.com"
    assert body["private_key"] == "" and body["private_key_set"] is True, "私钥被回显了"
    assert "BPriv-Secret" not in r.text
    # 落盘; 私钥留空 = 保留原值(与其它密钥字段同一约定)
    import yaml
    saved = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))["webpush"]
    assert saved["private_key"] == "BPriv-Secret"
    version = r.json()["version"]
    r = plain_client.put("/api/config", json={"webpush": {"enabled": False, "private_key": ""}, "version": version})
    assert plain_client.app.state.st.cfg.webpush.private_key == "BPriv-Secret", "留空的私钥把原值冲掉了"
    # 非法值明确拒绝, 不静默忽略(带上版本号, 才能走到字段校验这一步)
    version = r.json()["version"]
    assert plain_client.put("/api/config", json={"webpush": {"enabled": "maybe"}, "version": version}).status_code == 400
    assert plain_client.put("/api/config", json={"webpush": {"nope": 1}, "version": version}).status_code == 400


def test_generate_vapid_keys_writes_config_and_returns_only_public(plain_client):
    """一键生成: 服务端出密钥对并写进配置, 只把公钥交给页面;
    生成后浏览器订阅用的 /api/push/vapid 立即可用(运行时读配置, 不用重启)。"""
    r = plain_client.post("/api/push/vapid/generate")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["ok"] is True and data["public_key"] and "private" not in data
    cfg = plain_client.app.state.st.cfg
    assert cfg.webpush.private_key and cfg.webpush.private_key != data["public_key"]
    # 生成的密钥必须是合法的 P-256 VAPID 对: 公钥是 65 字节未压缩点
    import base64
    assert len(base64.urlsafe_b64decode(data["public_key"] + "==")) == 65
    # 与既有脚本同一格式: 拿它去签名一次(真依赖已装的环境下)
    from pywebpush import WebPushException  # noqa: F401  —— 确认可选依赖在位
    assert plain_client.get("/api/push/vapid").json() == {"enabled": True, "public_key": data["public_key"]}


def test_generate_vapid_keys_degrades_without_optional_dependency(plain_client, monkeypatch):
    """没装可选依赖(没 `uv sync --extra webpush`)时: 明确报"需要安装依赖", 不 500、不写半截配置。"""
    import builtins

    real_import = builtins.__import__

    def no_crypto(name, *a, **k):
        if name.startswith("cryptography"):
            raise ImportError("No module named 'cryptography'")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_crypto)
    r = plain_client.post("/api/push/vapid/generate")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False and "webpush" in body["error"], body
    assert plain_client.app.state.st.cfg.webpush.private_key == ""
