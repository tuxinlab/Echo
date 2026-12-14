"""送达账本(T61): 渠道投递结果记账/已读/并发安全 —— 假网关不触网."""
import datetime as dt
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import FakeGateway, make_test_cfg
from echo.api import create_app
from echo.api import state as api_state
from echo.config import PushCfg


def test_record_ack_unread_roundtrip(tmp_path):
    """fail 未读 → unread True; ack → 已读熄灯; 成功覆盖 → 直接 unread False."""
    from echo.services.triggers import (
        ack_delivery,
        load_delivery,
        record_delivery,
        unread_delivery,
    )

    cfg = make_test_cfg(tmp_path)
    assert load_delivery(cfg) == {} and unread_delivery(cfg) is False
    record_delivery(cfg, "push", result="fail", hint="4xx 多为 key 不对")
    d = load_delivery(cfg)
    assert d["push"]["result"] == "fail" and d["push"]["read"] is False
    assert unread_delivery(cfg) is True
    ack_delivery(cfg)
    assert load_delivery(cfg)["push"]["read"] is True and unread_delivery(cfg) is False
    record_delivery(cfg, "push", result="ok")
    assert unread_delivery(cfg) is False


def test_save_state_preserves_delivery_section(tmp_path):
    """调度整本覆写与送达记账各写各的段(生产里是同一个文件): 谁也不能抹掉对方的账.

    场景: 设置页 ack 之后, 调度循环拿着内存账(没有 delivery 键)落账,
    已读标记必须幸存; 反向亦然。"""
    from echo.services.triggers import (
        _load_state,
        _save_state,
        load_delivery,
        record_delivery,
        unread_delivery,
    )

    cfg = make_test_cfg(tmp_path)
    Path(cfg.storage.data_dir).mkdir(parents=True, exist_ok=True)
    state_path = Path(cfg.storage.data_dir) / "triggers_state.json"
    _save_state(state_path, {"task_due": {"t1": {"due": "2026-12-11 11:13"}}})
    record_delivery(cfg, "push", result="fail", hint="x")
    # 调度循环的内存账不含 delivery 键, 整本覆写 → 盘上送达账本必须幸存
    _save_state(state_path,
                {"task_due": {"t1": {"due": "2026-12-11 11:13", "overdue_date": "2026-12-11"}}})
    d = load_delivery(cfg)
    assert d["push"]["result"] == "fail" and unread_delivery(cfg) is True
    assert _load_state(state_path)["task_due"]["t1"]["overdue_date"] == "2026-12-11"


@pytest.fixture
async def trig_env(tmp_path, db):
    """与 test_proactivity.py:79-85 同款: (cfg, gw, db, state, state_path)."""
    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    state: dict = {}
    state_path = tmp_path / "st.json"
    return cfg, gw, db, state, state_path


async def test_scan_task_due_records_push_failure_and_broadcasts(trig_env, monkeypatch):
    """后台投递失败 → 账本 fail 未读 + change(push_status) 广播; 成功覆盖为 ok 熄灯."""
    from echo.config import PushCfg
    from echo.services import triggers
    from echo.services.tasks import TaskService

    cfg, gw, db, state, state_path = trig_env
    cfg.push = PushCfg(provider="bark", bark_url="https://api.day.app", bark_key="k")
    calls, broadcasts = [], []

    async def fail_push(cfg_, title, body):
        calls.append(title)
        return False, "4xx 多为 key 不对"

    class Hub:
        count = 1

        async def broadcast(self, ev):
            broadcasts.append(ev)

    monkeypatch.setattr(triggers, "send_push", fail_push)
    n = dt.datetime.now()
    await TaskService(db).create("发布新的代码", due_at=n - dt.timedelta(minutes=2))
    await triggers.scan_task_due(cfg, gw, db, state, state_path, Hub(), n)
    d = triggers.load_delivery(cfg)
    assert calls and d["push"]["result"] == "fail" and d["push"]["read"] is False
    assert triggers.unread_delivery(cfg) is True
    assert any(ev.get("kinds") == ["push_status"] for ev in broadcasts)

    # 重新武装(state 清空模拟改期)后投递成功: 覆盖为 ok, 红点自灭
    async def ok_push(cfg_, title, body):
        return True, ""

    monkeypatch.setattr(triggers, "send_push", ok_push)
    state.clear()
    await triggers.scan_task_due(cfg, gw, db, state, state_path, Hub(), n)
    assert triggers.load_delivery(cfg)["push"]["result"] == "ok"
    assert triggers.unread_delivery(cfg) is False


async def test_deliver_skips_ledger_when_push_disabled(tmp_path):
    """provider=none: 不记账不亮灯 —— 未配置渠道不算故障(spec §5)."""
    from echo.services import triggers

    cfg = make_test_cfg(tmp_path)
    assert cfg.push.provider == "none"
    await triggers._deliver(cfg, None, "内容", name="trigger", level="p1",
                            reason="r", title="Echo")
    assert triggers.load_delivery(cfg) == {}


def _make_client(tmp_path, monkeypatch):
    """自建 app 骨架(test_api.py:38-49 同款): 需要预设 push 配置时用它."""
    cfg = make_test_cfg(tmp_path)
    cfg.push = PushCfg(provider="bark", bark_url="https://api.day.app", bark_key="k")
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
    return TestClient(create_app(cfg))


def test_push_status_endpoints_roundtrip(tmp_path, monkeypatch):
    """状态查询/ack/测试往返: 测试路径的失败不亮红点(用户在场已亲眼看到)."""
    with _make_client(tmp_path, monkeypatch) as c:
        assert c.get("/api/push/status").json() == {"push": None, "webpush": None, "unread": False}

        async def fail_push(cfg, title, body):
            return False, "4xx 多为 key 不对"

        monkeypatch.setattr("echo.api.routes.webpush.send_push", fail_push)
        r = c.post("/api/push/test", json={"channel": "push"}).json()
        assert r["ok"] is False and "4xx" in r["hint"]
        s = c.get("/api/push/status").json()
        assert s["push"]["result"] == "fail" and s["push"]["read"] is True
        assert s["unread"] is False

        async def ok_push(cfg, title, body):
            return True, ""

        monkeypatch.setattr("echo.api.routes.webpush.send_push", ok_push)
        assert c.post("/api/push/test", json={"channel": "push"}).json()["ok"] is True
        assert c.get("/api/push/status").json()["push"]["result"] == "ok"
        assert c.post("/api/push/status/ack").json() == {"ok": True}
        assert c.post("/api/push/test", json={"channel": "nope"}).json()["ok"] is False


def test_push_test_webpush_no_subscription(tmp_path, monkeypatch):
    """webpush 测试: 没有任何订阅时给出可落地的指引, 不算投递成功.

    默认 cfg(webpush.enabled=False) → send_web_push 返回 (0,0) → 引导去订阅."""
    with _make_client(tmp_path, monkeypatch) as c:
        r = c.post("/api/push/test", json={"channel": "webpush"}).json()
    assert r["ok"] is False and "订阅" in r["error"]


def test_push_status_requires_token(tmp_path, monkeypatch):
    """三端点挂在 /api 鉴权树内: 无 token 一律 401(test_api.py:38-49 同款)."""
    cfg = make_test_cfg(tmp_path)
    cfg.push = PushCfg(provider="bark", bark_url="https://api.day.app", bark_key="k")
    cfg.auth.tokens = ["secret-token"]
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
    with TestClient(create_app(cfg)) as c:
        assert c.get("/api/push/status").status_code == 401
        assert c.get("/api/push/status",
                     headers={"Authorization": "Bearer secret-token"}).status_code == 200
        assert c.post("/api/push/test", json={"channel": "push"}).status_code == 401


def test_browser_perm_button_wired_in_settings():
    """T61 追加: 浏览器通知权限按钮 —— requestPermission 必须有用户手势入口.

    以前唯一的申请点在提醒到达时(push.js), 无手势申请被浏览器静默拒绝,
    权限停在 default → 后台系统通知永远出不来(真机复现)。"""
    js = (Path(__import__("os").path.dirname(__import__("os").path.dirname(
        __import__("os").path.abspath(__file__)))) / "web" / "js" / "ui" / "settings.js").read_text(encoding="utf-8")
    zh = Path(__import__("os").path.dirname(__import__("os").path.dirname(
        __import__("os").path.abspath(__file__)))) / "web" / "js" / "locales" / "zh-CN.js"
    en = Path(__import__("os").path.dirname(__import__("os").path.dirname(
        __import__("os").path.abspath(__file__)))) / "web" / "js" / "locales" / "en-US.js"
    assert 'id="btn-browser-perm"' in js, "通知区缺浏览器通知权限按钮"
    assert "Notification.requestPermission" in js, "按钮没有接 requestPermission(点了没用)"
    assert "btn-browser-perm" not in js.split("notifySection")[0], "按钮出现在通知区之外"
    for table in (zh, en):
        for key in ("settings.notify.browserPerm", "settings.notify.browserPerm.enable",
                    "settings.notify.browserPerm.granted", "settings.notify.browserPerm.denied",
                    "settings.notify.browserPerm.grantedToast", "settings.notify.browserPerm.deniedToast",
                    "settings.notify.browserPerm.hint"):
            assert f'"{key}"' in table.read_text(encoding="utf-8"), f"{table.name} 缺 {key}"
