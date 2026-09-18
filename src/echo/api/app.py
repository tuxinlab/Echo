"""应用装配: 生命周期 / 鉴权 / 路由挂载 / WebSocket / 静态客户端."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..config import Config, load_config
from ..db import init_db
from ..services.triggers import scheduler_loop
from .deps import require_auth
from .routes import chat as chat_routes
from .routes import config as config_routes
from .routes import events as events_routes
from .routes import files as files_routes
from .routes import mcp as mcp_routes
from .routes import memories as memories_routes
from .routes import pet as pet_routes
from .routes import sessions as sessions_routes
from .routes import system as system_routes
from .routes import tasks as tasks_routes
from .routes import today as today_routes
from .routes import webpush as webpush_routes
from .state import AppState
from .ws import ws_endpoint

log = logging.getLogger("echo.api")


def create_app(cfg: Config | None = None, config_path: str = "config.yaml") -> FastAPI:
    app = FastAPI(title="Echo", version=__version__, lifespan=_lifespan)
    app.state.cfg = cfg if cfg is not None else load_config(config_path)

    # 页面可与后端不同源(桌面壳加载本地页面/云页面指回云后端), 鉴权由 token 负责
    # allow_private_network: Tauri 壳源(tauri.localhost)访问本机后端属私有网络请求,
    # WebView2 的 PNA 预检要求后端明确放行, 否则 fetch 直接失败
    app.add_middleware(CORSMiddleware, allow_origins=["*"],
                       allow_methods=["*"], allow_headers=["*"],
                       allow_private_network=True)

    api = app.state.api = _api_router(mcp_enabled=app.state.cfg.mcp.enabled)
    app.include_router(api)

    # ---- WebSocket 推送通道(客户端长连, 触发器/提醒直达) ----------------------
    @app.websocket("/ws")
    async def ws_route(websocket: WebSocket):
        cfg_now: Config = app.state.cfg
        await ws_endpoint(websocket, app.state.st.hub, cfg_now.auth.tokens)

    # ---- 静态客户端 -----------------------------------------------------------
    web_dir = Path(__file__).resolve().parents[3] / "web"
    if web_dir.exists():
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")

    return app


def _api_router(mcp_enabled: bool = False):
    api = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])
    api.include_router(system_routes.router)
    api.include_router(config_routes.router)
    api.include_router(sessions_routes.router)
    api.include_router(chat_routes.router)
    api.include_router(tasks_routes.router)
    api.include_router(today_routes.router)
    api.include_router(events_routes.router)
    api.include_router(memories_routes.router)
    api.include_router(files_routes.router)
    api.include_router(pet_routes.router)
    api.include_router(webpush_routes.router)
    if mcp_enabled:  # MCP 出口(T31): 默认关闭, config.mcp.enabled 开启
        api.include_router(mcp_routes.router)
    return api


async def _lifespan(app: FastAPI):
    st = AppState(app.state.cfg)
    app.state.st = st
    app.state.hub = st.hub
    await init_db(st.engine)
    sched = asyncio.create_task(
        scheduler_loop(app.state.cfg, st.gw, st.sm, st.data_dir, hub=st.hub,
                       memory=st.memory))  # 与路由共用同一记忆后端实例
    log.info("Echo v%s 就绪", __version__)
    yield
    sched.cancel()
    try:
        await sched  # 等任务真正退出: 循环可能正持有 DB 会话(到期扫描), 不能带着连接 dispose
    except asyncio.CancelledError:
        pass
    await st.engine.dispose()
