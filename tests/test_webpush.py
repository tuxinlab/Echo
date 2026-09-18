"""Web Push 兜底测试(T21): 订阅存取/公钥下发/离线投递时机/死订阅清理."""
import pytest
from fastapi.testclient import TestClient
from pywebpush import WebPushException

from conftest import FakeGateway, make_test_cfg
from echo.api import create_app
from echo.api import state as api_state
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
        return 1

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
        sent = await wp.send_web_push(cfg, store, "Echo", "早报")
    finally:
        wp._push_one = orig
    assert sent == 1
    assert list(store.all()) == ["https://push.example.com/alive"]  # 死订阅已清理


def test_send_web_push_skips_when_disabled(tmp_path):
    cfg = make_test_cfg(tmp_path)  # 未启用
    store = wp.SubscriptionStore(tmp_path / "subs.json")
    store.add("https://push.example.com/a", "p", "a")
    # enabled=False 直接返回 0, 不碰网络(_push_one 未被调用即可由返回值推断)
    import asyncio
    assert asyncio.run(wp.send_web_push(cfg, store, "t", "b")) == 0
