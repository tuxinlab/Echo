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
    _warn_insecure_exposure(app.state.cfg)

    # 页面可与后端不同源(桌面壳加载本地页面/云页面指回云后端), 鉴权由 token 负责
    # allow_private_network: Tauri 壳源(tauri.localhost)访问本机后端属私有网络请求,
    # WebView2 的 PNA 预检要求后端明确放行, 否则 fetch 直接失败
    app.add_middleware(CORSMiddleware, allow_origins=["*"],
                       allow_methods=["*"], allow_headers=["*"],
                       allow_private_network=True)

    @app.middleware("http")
    async def _security_headers(request, call_next):
        """Referrer-Policy 尤其要紧: 附件/WS/分享页走 ?token= 查询串,
        松散的 referer 会把令牌带进第三方站点的访问日志."""
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        # 本项目没有构建步骤, 文件名不带内容哈希(js/main.js 永远是这个名字)。
        # 缺 Cache-Control 时浏览器改用"启发式新鲜度"(约 Last-Modified 年龄的一成)自行决定,
        # 改版后就容易撞上"新 HTML + 旧模块"的混搭 —— ESM 会直接抛 does not provide an export,
        # 而 GET /api/today 这种也会被缓存成昨天的数据。
        # no-cache 不等于不缓存: 每次都带 ETag 去问, 没变只回 304, 省下的是体积而不是那次往返。
        path = request.url.path
        if path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        elif not path.startswith("/ws"):
            resp.headers.setdefault("Cache-Control", "no-cache")
        return resp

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


def _warn_insecure_exposure(cfg: Config) -> None:
    """auth.tokens 留空的前提是"只监听本机"; 一旦对外监听或开 MCP, 第二大脑就是公开的."""
    if cfg.auth.tokens:
        return
    risky = []
    if cfg.server.host not in ("127.0.0.1", "localhost", "::1"):
        risky.append(f"server.host={cfg.server.host}(非本机可连)")
    if cfg.mcp.enabled:
        risky.append("mcp.enabled(外部 AI 可读写记忆/待办)")
    if risky:
        log.warning("auth.tokens 为空且 %s —— 任何能访问到该端口的人都能读取你的全部记忆与待办; "
                    "请配置 auth.tokens 或收回到 127.0.0.1", ", ".join(risky))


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
    st.warm = _warm_pet_pipeline(app.state.cfg)
    log.info("Echo v%s 就绪", __version__)
    yield
    sched.cancel()
    if st.warm is not None:
        st.warm.cancel()   # 线程里的下载停不掉, 但至少不再有人等它
    try:
        await sched  # 等任务真正退出: 循环可能正持有 DB 会话(到期扫描), 不能带着连接 dispose
    except asyncio.CancelledError:
        pass
    await st.engine.dispose()


def _warm_pet_pipeline(cfg: Config):
    """用自定义桌宠的用户: 后台预热抠图模型(首次约 170MB 下载), 别把代价留给第一次上传."""
    pc = cfg.persona
    if not (pc.pet_mode == "custom" or pc.pet_sheet_id):
        return None

    async def _run() -> None:
        try:
            from ..pet.sheet import warm_rembg
            await asyncio.to_thread(warm_rembg)
        except Exception as e:  # noqa: BLE001  可选依赖缺失/下载失败都不该影响启动
            log.info("桌宠抠图模型未预热(%s); 生成精灵图时会自动降级", str(e)[:120])

    return asyncio.create_task(_run())
