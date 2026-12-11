"""Web Push 订阅路由(T21): VAPID 公钥下发 + 浏览器订阅的存/取/删.

订阅本体由浏览器生成(endpoint + keys), 服务端只存储与投递;
投递时机由 services.triggers._deliver 决定(无在线客户端才兜底)。
私钥永不出 API; 鉴权挂在 /api 路由树内复用 require_auth。

endpoint 是"服务端将来要主动 POST 过去的地址", 所以按链接摄取同一套规则校验:
不设限就等于把 /push/subscribe 变成第二条 SSRF——注册一个 http://127.0.0.1:8317/…
之后每次兜底推送都会带着 VAPID 头打到自己脸上(云主机上还有元数据服务)。
"""
from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from ...services.ingest import host_allowed
from ...services.push import send_push
from ...services.triggers import (
    ack_delivery,
    load_delivery,
    record_delivery,
    unread_delivery,
)
from ...services.webpush import generate_vapid_keys, send_web_push, store_for
from ..deps import get_state
from ..state import AppState

router = APIRouter()


@router.post("/push/vapid/generate")
async def vapid_generate(st: AppState = Depends(get_state)):
    """设置页「生成密钥」(T62): 服务端出一对 VAPID 密钥, 直接写进配置并落盘,
    只把公钥交给页面 —— 私钥不出 API, 页面也从不持有它。

    注意: 重新生成会让已有浏览器的订阅全部失效(它们是用旧公钥订阅的),
    所以已有密钥时拒绝, 要换密钥请先在配置里清掉旧的。"""
    if st.cfg.webpush.private_key:
        return {"ok": False, "replaced": True,
                "error": "已有密钥。重新生成会让已订阅的浏览器全部失效; 确要更换请手工编辑"
                         " config.yaml 清空 webpush.private_key 后重启, 再回到这里生成",
                "public_key": st.cfg.webpush.public_key}
    try:
        public_key, private_key = generate_vapid_keys()
    except RuntimeError as e:   # 可选依赖未安装
        return {"ok": False, "error": str(e)}
    st.cfg.apply_edit({"webpush": {"enabled": True, "public_key": public_key,
                                   "private_key": private_key}})
    try:
        st.cfg.save_to_file()
    except OSError:
        pass   # 写不回文件(只读挂载): 本次运行内已生效, 页面会如实提示
    # 与 PUT /api/config 同一契约: 版本号变了要告诉调用方, 否则设置页的下一次保存带着旧版本必 409;
    # 广播让已打开的设置页/其它端把配置刷新到刚生成的状态
    await st.hub.broadcast({"type": "config"})
    return {"ok": True, "public_key": public_key, "version": st.cfg.disk_version()}


@router.get("/push/vapid")
async def vapid_public(st: AppState = Depends(get_state)):
    """下发 VAPID 公钥(浏览器 PushManager.subscribe 的 applicationServerKey)."""
    wp = st.cfg.webpush
    ok = bool(wp.enabled and wp.public_key)
    return {"enabled": ok, "public_key": wp.public_key if ok else ""}


class SubscribeBody(BaseModel):
    endpoint: str
    keys: dict


@router.post("/push/subscribe")
async def subscribe(body: SubscribeBody, request: Request,
                    st: AppState = Depends(get_state)):
    keys = body.keys or {}
    if not keys.get("p256dh") or not keys.get("auth"):
        return {"ok": False, "error": "订阅信息不完整"}
    if not body.endpoint.startswith("https://"):
        # 真实推送服务(FCM/Mozilla/Web Push 规范)一律 https; 放 http 就等于允许明文内网地址
        return {"ok": False, "error": "推送端点必须是 https"}
    if not await host_allowed(body.endpoint):
        return {"ok": False, "error": "推送端点不能指向本机或内网保留地址"}
    store_for(st.cfg).add(body.endpoint, str(keys["p256dh"]), str(keys["auth"]),
                          request.headers.get("user-agent", ""))
    return {"ok": True}


class UnsubscribeBody(BaseModel):
    endpoint: str


@router.post("/push/unsubscribe")
async def unsubscribe(body: UnsubscribeBody, st: AppState = Depends(get_state)):
    store_for(st.cfg).remove(body.endpoint)
    return {"ok": True}


@router.get("/push/status")
async def push_status(st: AppState = Depends(get_state)):
    """送达账本(T61): 各渠道最近一次投递结果; unread=有失败未被查看(前端齿轮红点)."""
    d = load_delivery(st.cfg)
    return {"push": d.get("push"), "webpush": d.get("webpush"),
            "unread": unread_delivery(st.cfg)}


@router.post("/push/status/ack")
async def push_status_ack(st: AppState = Depends(get_state)):
    """查看即已读: 打开设置页通知区即调用, 红点熄灭(下次失败再亮)."""
    ack_delivery(st.cfg)
    return {"ok": True}


class TestBody(BaseModel):
    channel: str   # "push" | "webpush"


@router.post("/push/test")
async def push_test(body: TestBody, st: AppState = Depends(get_state)):
    """真实路径直测(T61): 不过预算门、不落 inbox —— 用户主动动作,
    测的就是"这条路现在通不通"。投递结果照常记账且 read=True:
    用户当场已亲眼看到结果, 不该再亮红点。"""
    title = "Echo · 测试提醒"
    content = "这是一条测试提醒: 你看到它, 说明这条渠道是通的。"
    if body.channel == "push":
        if st.cfg.push.provider == "none":
            return {"ok": False, "error": "手机推送未配置(设置 → 通知与推送)"}
        ok, hint = await send_push(st.cfg.push, title, content)
        record_delivery(st.cfg, "push", result="ok" if ok else "fail",
                        hint=hint, read=True)
        return {"ok": ok, **({} if ok else {"hint": hint})}
    if body.channel == "webpush":
        sent, total = await send_web_push(st.cfg, store_for(st.cfg), title, content,
                                          tag=f"测试提醒 {dt.datetime.now():%H:%M:%S}")
        if total == 0:
            return {"ok": False,
                    "error": "还没有任何浏览器订阅: 到目标浏览器 设置 → 通知与推送 开启一次"}
        ok = sent == total
        record_delivery(st.cfg, "webpush", result="ok" if ok else "fail",
                        hint="" if ok else f"{total - sent}/{total} 条投递失败",
                        read=True)
        return {"ok": ok, "sent": sent, "total": total}
    return {"ok": False, "error": f"未知渠道: {body.channel}"}
