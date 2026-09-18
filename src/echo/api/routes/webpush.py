"""Web Push 订阅路由(T21): VAPID 公钥下发 + 浏览器订阅的存/取/删.

订阅本体由浏览器生成(endpoint + keys), 服务端只存储与投递;
投递时机由 services.triggers._deliver 决定(无在线客户端才兜底)。
私钥永不出 API; 鉴权挂在 /api 路由树内复用 require_auth。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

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
    if not body.endpoint.startswith(("https://", "http://")) \
            or not keys.get("p256dh") or not keys.get("auth"):
        return {"ok": False, "error": "订阅信息不完整"}
    store_for(st.cfg).add(body.endpoint, str(keys["p256dh"]), str(keys["auth"]),
                          request.headers.get("user-agent", ""))
    return {"ok": True}


class UnsubscribeBody(BaseModel):
    endpoint: str


@router.post("/push/unsubscribe")
async def unsubscribe(body: UnsubscribeBody, st: AppState = Depends(get_state)):
    store_for(st.cfg).remove(body.endpoint)
    return {"ok": True}
