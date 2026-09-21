"""桌宠管线不占事件循环 / 推送订阅的 SSRF 边界 / 落盘原子性.

这三类的共性是"平时看不出来": 前者在有人上传视频时才冻住整站, 后者要等崩溃
时机刚好卡在写文件那一瞬, 而订阅端点被填成内网地址则是每次都悄悄替攻击者发请求。
"""
import io
import json
import threading
from pathlib import Path

import pytest
from starlette.datastructures import UploadFile

from conftest import FakeGateway, make_test_cfg
from echo import fsio
from echo.api import state as api_state
from echo.api.routes import pet as pet_routes
from echo.api.routes import today as today_routes
from echo.api.routes import webpush as webpush_routes
from echo.api.state import AppState
from echo.db import init_db
from echo.pet import avatar as pet_avatar_mod
from echo.pet import sheet as pet_sheet_mod
from echo.services import planner
from echo.services import webpush as wp

ROOT = Path(__file__).resolve().parent.parent
_OK_KEYS = {"p256dh": "K", "auth": "A"}


class _Req:
    """最小 Request 替身: 这两个路由只读 headers."""

    def __init__(self, ua: str = "pytest"):
        self.headers = {"user-agent": ua}


def _upload(name: str, data: bytes = b"GIF89a-fake", mime: str = "image/gif") -> UploadFile:
    return UploadFile(filename=name, file=io.BytesIO(data), headers={"content-type": mime})


async def _state(tmp_path, monkeypatch):
    cfg = make_test_cfg(tmp_path)
    cfg._path = tmp_path / "config.yaml"   # 别把测试写盘写到仓库根的 config.yaml
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
    st = AppState(cfg)
    await init_db(st.engine)
    return st


def _leftover_tmp(dirpath: Path) -> list[str]:
    return [p.name for p in dirpath.iterdir() if p.name.endswith(".tmp")] if dirpath.exists() else []


# ---- 桌宠管线必须离开事件循环 ----

async def test_pet_video_pipeline_runs_off_the_event_loop(tmp_path, monkeypatch):
    seen = {}

    def fake_process_multi(videos, td, **kw):
        seen["in_main_thread"] = threading.current_thread() is threading.main_thread()
        return b"RIFFfakeWEBP", {"actions": [{"name": "idle", "frames": 1}]}

    monkeypatch.setattr(pet_sheet_mod, "process_multi", fake_process_multi)
    st = await _state(tmp_path, monkeypatch)
    try:
        r = await pet_routes.pet_video(file=_upload("a.gif"), action="idle", st=st)
        assert r["applied"] is True
        assert seen["in_main_thread"] is False, "管线在主线程 = 生成期间整站卡死"
    finally:
        await st.engine.dispose()


async def test_pet_avatar_runs_off_the_event_loop(tmp_path, monkeypatch):
    seen = {}

    def fake_process(data):
        seen["in_main_thread"] = threading.current_thread() is threading.main_thread()
        return b"png-bytes", "image/png"

    monkeypatch.setattr(pet_avatar_mod, "process_avatar", fake_process)
    st = await _state(tmp_path, monkeypatch)
    try:
        r = await pet_routes.pet_avatar(file=_upload("pet.png", b"png-src", "image/png"), st=st)
        assert r["ok"] is True
        assert seen["in_main_thread"] is False
    finally:
        await st.engine.dispose()


async def test_video_upload_rejects_unknown_action_and_suffix(tmp_path, monkeypatch):
    st = await _state(tmp_path, monkeypatch)
    try:
        with pytest.raises(Exception) as e:          # noqa: B017  HTTPException
            await pet_routes.pet_video(file=_upload("a.gif"), action="dance", st=st)
        assert e.value.status_code == 400
        with pytest.raises(Exception) as e2:  # noqa: B017
            await pet_routes.pet_video(file=_upload("a.exe"), action="idle", st=st)
        assert e2.value.status_code == 415
    finally:
        await st.engine.dispose()


def test_rembg_warmup_is_quiet_without_rembg(monkeypatch):
    """没装 rembg 时预热要安静返回: 它在启动路径上, 抛异常就等于拖垮启动."""
    monkeypatch.setattr(pet_sheet_mod, "resolve_bg", lambda bg: "white")
    assert pet_sheet_mod.warm_rembg() is False


def test_rembg_warmup_swallows_model_load_failure(monkeypatch):
    monkeypatch.setattr(pet_sheet_mod, "resolve_bg", lambda bg: "rembg")

    def boom():
        raise RuntimeError("模型下载失败")

    monkeypatch.setattr(pet_sheet_mod, "_rembg_session_cached", boom)
    assert pet_sheet_mod.warm_rembg() is False   # 不抛: 生成路径本就会降级为色键


# ---- 推送订阅是第二条 SSRF 通道 ----

async def test_subscribe_requires_https(tmp_path, monkeypatch):
    st = await _state(tmp_path, monkeypatch)
    try:
        r = await webpush_routes.subscribe(
            webpush_routes.SubscribeBody(endpoint="http://push.test/a", keys=_OK_KEYS),
            _Req(), st)
        assert r["ok"] is False and "https" in r["error"]
        r2 = await webpush_routes.subscribe(
            webpush_routes.SubscribeBody(endpoint="https://push.test/a", keys={}), _Req(), st)
        assert r2["ok"] is False
    finally:
        await st.engine.dispose()


async def test_subscribe_rejects_loopback_and_metadata(tmp_path, monkeypatch):
    """走真实守卫: 数字地址不需要 DNS 就能判, 注册成功等于以后每次推送都替攻击者发请求."""
    st = await _state(tmp_path, monkeypatch)
    try:
        for bad in ("https://127.0.0.1:8317/api/memories", "https://[::1]/x",
                    "https://169.254.169.254/latest/meta-data/"):
            r = await webpush_routes.subscribe(
                webpush_routes.SubscribeBody(endpoint=bad, keys=_OK_KEYS), _Req(), st)
            assert r["ok"] is False, f"{bad} 不该被接受"
            assert "内网" in r["error"]
        assert wp.store_for(st.cfg).all() == {}
    finally:
        await st.engine.dispose()


def test_subscription_store_is_capped(tmp_path):
    store = wp.SubscriptionStore(tmp_path / "subs.json")
    for i in range(wp.MAX_SUBSCRIPTIONS + 7):
        store.add(f"https://push.test/{i}", "K", "A")
    left = store.all()
    assert len(left) == wp.MAX_SUBSCRIPTIONS, "订阅来自可写接口, 不封顶就能被堆爆文件"
    assert f"https://push.test/{wp.MAX_SUBSCRIPTIONS + 6}" in left   # 淘汰的是最旧的


# ---- 落盘原子性 ----

def test_atomic_write_leaves_no_tmp_and_roundtrips(tmp_path):
    p = tmp_path / "x.json"
    fsio.atomic_write_text(p, '{"a": 1}')
    fsio.atomic_write_text(p, '{"a": 2}')
    assert json.loads(p.read_text(encoding="utf-8")) == {"a": 2}
    assert not (tmp_path / "x.json.tmp").exists()


@pytest.mark.parametrize("rel", ["src/echo/config.py", "src/echo/services/webpush.py",
                                 "src/echo/services/planner.py", "src/echo/services/triggers.py"])
def test_state_and_config_files_write_atomically(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert "atomic_write_text" in src, f"{rel} 仍在直接 write_text(半截文件会静默生效)"


def test_config_save_survives_repeated_writes(tmp_path):
    cfg = make_test_cfg(tmp_path)
    cfg._path = tmp_path / "config.yaml"
    cfg._raw = {}
    cfg.apply_edit({"proactivity": {"level": 2}})
    cfg.save_to_file()
    cfg.apply_edit({"proactivity": {"level": 5}})
    cfg.save_to_file()
    assert "level: 5" in cfg.path.read_text(encoding="utf-8")
    assert _leftover_tmp(tmp_path) == []


def test_plan_save_and_today_load_roundtrip(tmp_path):
    cfg = make_test_cfg(tmp_path)
    planner.save_plan(cfg, {"top": ["喂猫"], "note": "先办这事"})
    plan = today_routes._load_plan(cfg)
    assert plan and plan["top"] == ["喂猫"]
    assert _leftover_tmp(Path(cfg.storage.data_dir)) == []


def test_subscription_file_roundtrips(tmp_path):
    store = wp.SubscriptionStore(tmp_path / "sub" / "subs.json")
    store.add("https://push.test/a", "K1", "A1", "pytest")
    store.add("https://push.test/a", "K2", "A1", "pytest")   # 同端点覆盖不重复
    left = store.all()
    assert list(left) == ["https://push.test/a"]
    assert left["https://push.test/a"]["p256dh"] == "K2"
    assert left["https://push.test/a"]["user_agent"] == "pytest"
    assert _leftover_tmp(tmp_path / "sub") == []
