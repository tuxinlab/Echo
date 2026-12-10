"""应用装配: 生命周期 / 鉴权 / 路由挂载 / WebSocket / 静态客户端."""
from __future__ import annotations

import asyncio
import logging
import os
import sys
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
from .routes import llm as llm_routes
from .routes import mcp as mcp_routes
from .routes import memories as memories_routes
from .routes import pet as pet_routes
from .routes import reminders as reminders_routes
from .routes import sessions as sessions_routes
from .routes import system as system_routes
from .routes import tasks as tasks_routes
from .routes import today as today_routes
from .routes import webpush as webpush_routes
from .state import AppState
from .ws import ws_endpoint

log = logging.getLogger("echo.api")

# 请求体硬上限: 宠物视频上传 100MB 是最大的合法请求, 留余量到 120MB。
# 不设上限的话, 一个无 Content-Length 的分块请求就能边传输边把磁盘/内存灌满
# (Starlette 对超 1MB 的 multipart 先落临时文件)。
MAX_BODY_BYTES = 120 * 1024 * 1024


class _BodyTooLarge(Exception):
    pass


class BodyLimitMiddleware:
    """纯 ASGI 中间件: Content-Length 预检 + 分块传输流式计数, 超限 413."""

    def __init__(self, app, max_bytes: int = MAX_BODY_BYTES):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        for k, v in scope.get("headers", []):
            if k == b"content-length":
                try:
                    if int(v) > self.max_bytes:
                        await self._reject(send)
                        return
                except ValueError:
                    pass
                break
        received = 0
        started = False

        async def limited_receive():
            nonlocal received
            msg = await receive()
            if msg["type"] == "http.request":
                received += len(msg.get("body", b""))
                if received > self.max_bytes:
                    raise _BodyTooLarge()
            return msg

        async def send_wrapper(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, send_wrapper)
        except _BodyTooLarge:
            if not started:   # 响应已开头就只能截断连接
                await self._reject(send)

    @staticmethod
    async def _reject(send) -> None:
        body = b'{"detail": "request body too large"}'
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


def create_app(cfg: Config | None = None, config_path: str = "config.yaml") -> FastAPI:
    app = FastAPI(title="Echo", version=__version__, lifespan=_lifespan)
    app.state.cfg = cfg if cfg is not None else load_config(config_path)
    _guard_insecure_exposure(app.state.cfg)

    # 页面可与后端不同源(桌面壳加载本地页面/云页面指回云后端), 鉴权由 token 负责
    # allow_private_network: Tauri 壳源(tauri.localhost)访问本机后端属私有网络请求,
    # WebView2 的 PNA 预检要求后端明确放行, 否则 fetch 直接失败
    app.add_middleware(CORSMiddleware, allow_origins=["*"],
                       allow_methods=["*"], allow_headers=["*"],
                       allow_private_network=True)
    app.add_middleware(BodyLimitMiddleware)

    @app.middleware("http")
    async def _security_headers(request, call_next):
        """Referrer-Policy 尤其要紧: 附件/WS/分享页走 ?token= 查询串,
        松散的 referer 会把令牌带进第三方站点的访问日志."""
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        # CSP 基线(纵深防御): script-src 'self' 让任何漏网的内联脚本/事件属性都无法执行。
        # connect-src 不设限: 浏览器模式可配置任意远程后端(设置页"更换后端地址")。
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src * data: blob:; connect-src *; font-src 'self' data:; "
            "object-src 'none'; base-uri 'self'; frame-ancestors 'none'")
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

    api = app.state.api = _api_router()
    app.include_router(api)

    # ---- WebSocket 推送通道(客户端长连, 触发器/提醒直达) ----------------------
    @app.websocket("/ws")
    async def ws_route(websocket: WebSocket):
        cfg_now: Config = app.state.cfg
        await ws_endpoint(websocket, app.state.st.hub, cfg_now.auth.tokens)

    # ---- 静态客户端 -----------------------------------------------------------
    # 冻结态(PyInstaller): web/ 作为 datas 打进包, 资源根在 sys._MEIPASS
    if getattr(sys, "frozen", False):
        web_dir = Path(getattr(sys, "_MEIPASS", "")) / "web"
    else:
        web_dir = Path(__file__).resolve().parents[3] / "web"
    if web_dir.exists():
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")

    return app


def _guard_insecure_exposure(cfg: Config) -> None:
    """auth.tokens 留空的前提是"只监听本机"; 对外监听时默认拒绝启动而不是只警告——
    一次"照抄 docker-compose"不该把整份第二大脑挂到网络上。
    出路三选一: 配 auth.tokens / 收回到 127.0.0.1 / 设 ECHO_INSECURE=1 显式担责。"""
    if cfg.auth.tokens:
        return
    loopback = ("127.0.0.1", "localhost", "::1")
    if cfg.server.host not in loopback:
        if os.environ.get("ECHO_INSECURE") == "1":
            log.warning("ECHO_INSECURE=1: 以无鉴权方式监听 %s —— 任何能访问该端口的人"
                        "都能读写你的全部记忆与待办", cfg.server.host)
        else:
            raise SystemExit(
                f"拒绝启动: server.host={cfg.server.host} 对外监听, 但 auth.tokens 为空。\n"
                "  1) 在 config.yaml 的 auth.tokens 里配一个随机长令牌(客户端设置里填同一令牌); 或\n"
                "  2) 把监听地址收回到 127.0.0.1(反向代理场景: 只绑本机, 由网关做 TLS/鉴权); 或\n"
                "  3) 明确接受风险时设环境变量 ECHO_INSECURE=1 再启动。")
    if cfg.mcp.enabled:
        log.warning("auth.tokens 为空且 mcp.enabled —— 外部 AI 可免鉴权读写记忆/待办, "
                    "建议配置 auth.tokens")


def _api_router():
    api = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])
    api.include_router(system_routes.router)
    api.include_router(config_routes.router)
    api.include_router(sessions_routes.router)
    api.include_router(chat_routes.router)
    api.include_router(llm_routes.router)   # 供应商档案: 每家各存一份连接, 一键切换
    api.include_router(tasks_routes.router)
    api.include_router(today_routes.router)
    api.include_router(reminders_routes.router)   # 提醒账本的可见入口(T48)
    api.include_router(events_routes.router)
    api.include_router(memories_routes.router)
    api.include_router(files_routes.router)
    api.include_router(pet_routes.router)
    api.include_router(webpush_routes.router)
    # MCP 出口(T31): 常驻挂载, 开关在 handler 里运行时读 cfg.mcp.enabled —— 设置页改完
    # 即时生效, 不必重启后端(T55); 关着时与没挂一样回 404
    api.include_router(mcp_routes.router)
    return api


async def _lifespan(app: FastAPI):
    st = AppState(app.state.cfg)
    app.state.st = st
    app.state.hub = st.hub
    await init_db(st.engine)
    # 迁移跑完再挂: 启动时的补列/回标不算"数据变了", 没必要给刚连上的客户端来一次刷新
    st.changes.install(st.engine)
    # 向量巡检(后台分批, 日志里给进度): 换 embedding 模型后旧向量不可比 → 自动重嵌;
    # 中途才配置 embedding、历史记忆没有向量 → 自动回填(T58)
    st.memory.start_embedding_maintenance()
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
    await st.changes.close()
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
