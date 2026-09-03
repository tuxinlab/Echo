"""路由依赖: 状态获取与鉴权."""
from __future__ import annotations

from fastapi import HTTPException, Request

from ..config import Config
from .state import AppState


def get_state(request: Request) -> AppState:
    return request.app.state.st


def get_cfg(request: Request) -> Config:
    return request.app.state.cfg


async def require_auth(request: Request) -> None:
    cfg: Config = request.app.state.cfg
    if not cfg.auth.tokens:
        return
    h = request.headers.get("authorization", "")
    token = h[7:] if h.lower().startswith("bearer ") else request.query_params.get("token")
    if token not in cfg.auth.tokens:
        raise HTTPException(401, "无效令牌")
