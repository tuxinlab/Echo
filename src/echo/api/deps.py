"""路由依赖: 状态获取与鉴权."""
from __future__ import annotations

import hmac
from typing import TYPE_CHECKING

from fastapi import HTTPException, Request

from ..config import Config
from .origin import origin_allowed

if TYPE_CHECKING:  # 运行时不得导入: state → ws → deps → state 会成环
    from .state import AppState


def get_state(request: Request) -> AppState:
    return request.app.state.st


def get_cfg(request: Request) -> Config:
    return request.app.state.cfg


def _deny_cross_origin(request: Request) -> None:
    """本地免认证模式只对同源/桌面壳开放.

    否则浏览器里打开的任意网页都能 fetch http://127.0.0.1:8317/api/memories ——
    不需要任何凭证就把整份第二大脑读走(CORS 是 * , 响应对该网页完全可读)。
    """
    if origin_allowed(request.headers.get("origin", ""), request.headers.get("host", "")):
        return
    raise HTTPException(403, "免令牌模式仅接受同源请求: 跨端访问请配置 auth.tokens")


def token_matches(token: str, tokens: list[str]) -> bool:
    """恒时比较: 逐候选 hmac 比较, 不让计时侧信道逐字节猜令牌."""
    return any(hmac.compare_digest(token, t) for t in tokens)


async def require_auth(request: Request) -> None:
    cfg: Config = request.app.state.cfg
    if not cfg.auth.tokens:
        _deny_cross_origin(request)
        return
    h = request.headers.get("authorization", "")
    token = h[7:] if h.lower().startswith("bearer ") else request.query_params.get("token")
    if not token or not token_matches(token, cfg.auth.tokens):
        raise HTTPException(401, "无效令牌")
