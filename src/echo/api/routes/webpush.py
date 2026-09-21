"""Web Push 订阅路由(T21): VAPID 公钥下发 + 浏览器订阅的存/取/删.

订阅本体由浏览器生成(endpoint + keys), 服务端只存储与投递;
投递时机由 services.triggers._deliver 决定(无在线客户端才兜底)。
私钥永不出 API; 鉴权挂在 /api 路由树内复用 require_auth。

endpoint 是"服务端将来要主动 POST 过去的地址", 所以按链接摄取同一套规则校验:
不设限就等于把 /push/subscribe 变成第二条 SSRF——注册一个 http://127.0.0.1:8317/…
之后每次兜底推送都会带着 VAPID 头打到自己脸上(云主机上还有元数据服务)。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from ...services.ingest import host_allowed
from ...services.webpush import store_for
from ..deps import get_state
from ..state import AppState

router = APIRouter()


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
