"""FastAPI: 路由 + 认证 + SSE + WebSocket 推送 + 配置 API + 桌宠提示词 + 静态托管."""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Request, UploadFile, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from . import __version__
from .config import Config, load_config
from .db import Attachment, Memory, Message, Session_, Task, build_engine, init_db, make_sessionmaker, now
from .llm import LLMGateway
from .memory import MemoryEngine
from .scheduler import scheduler_loop
from .services.chat import ChatService
from .services.tasks import parse_due
from .ws import Hub, ws_endpoint

log = logging.getLogger("echo.api")


class ChatBody(BaseModel):
    session_id: str | None = None
    content: str = Field(min_length=0)
    attachment_ids: list = Field(default_factory=list)


class TaskBody(BaseModel):
    title: str = Field(min_length=1, max_length=250)
    notes: str = ""
    due_at: str | None = None


class AppState:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.data_dir = Path(cfg.storage.data_dir).resolve()
        (self.data_dir / "files").mkdir(parents=True, exist_ok=True)
        self.engine = build_engine(self.data_dir / "echo.db")
        self.sm = make_sessionmaker(self.engine)
        self.gw = LLMGateway(cfg)
        self.memory = MemoryEngine(cfg, self.gw, self.sm)
        self.chat = ChatService(cfg, self.gw, self.memory, self.sm)
        self.hub = Hub()  # WebSocket 推送


def create_app(cfg: Config | None = None, config_path: str = "config.yaml") -> FastAPI:
    state: AppState | None = None

    async def lifespan(app: FastAPI):
        nonlocal state
        state = AppState(app.state.cfg)
        app.state.hub = state.hub
        await init_db(state.engine)
        sched = asyncio.create_task(
            scheduler_loop(app.state.cfg, state.gw, state.sm, state.data_dir,
                           hub=state.hub))
        log.info("Echo v%s 就绪", __version__)
        yield
        sched.cancel()
        await state.engine.dispose()

    app = FastAPI(title="Echo", version=__version__, lifespan=lifespan)
    app.state.cfg = cfg if cfg is not None else load_config(config_path)
    # 页面可与后端不同源(桌面壳加载本地页面/云页面指回云后端), 鉴权由 token 负责
    # allow_private_network: Tauri 壳源(tauri.localhost)访问本机后端属私有网络请求,
    # WebView2 的 PNA 预检要求后端明确放行, 否则 fetch 直接失败
    app.add_middleware(CORSMiddleware, allow_origins=["*"],
                       allow_methods=["*"], allow_headers=["*"],
                       allow_private_network=True)

    def st() -> AppState:
        assert state is not None
        return state

    async def require_auth(request: Request):
        cfg: Config = request.app.state.cfg
        if not cfg.auth.tokens:
            return
        h = request.headers.get("authorization", "")
        token = h[7:] if h.lower().startswith("bearer ") else request.query_params.get("token")
        if token not in cfg.auth.tokens:
            raise HTTPException(401, "无效令牌")

    api = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])

    # ---- health / settings -------------------------------------------
    @api.get("/health")
    async def health():
        return {"ok": True, "version": __version__}

    @api.get("/settings")
    async def settings():
        cfg = st().cfg
        async with st().sm() as s:
            n_msg = (await s.execute(select(func.count(Message.id)))).scalar()
            n_mem = (await s.execute(
                select(func.count(Memory.id)).where(Memory.active))).scalar()
            n_task = (await s.execute(
                select(func.count(Task.id)).where(Task.status == "open"))).scalar()
        return {
            "version": __version__,
            "llm": {"configured": st().gw.configured, "model": cfg.llm.model,
                    "vision": bool(cfg.llm.vision_model)},
            "embedding": {"enabled": cfg.embedding_ready, "model": cfg.embedding.model},
            "auth_required": bool(cfg.auth.tokens),
            "counts": {"messages": n_msg, "memories": n_mem, "open_tasks": n_task},
            "usage": dict(st().gw.usage),  # 进程启动以来累计
            "triggers_enabled": [t.name for t in cfg.triggers if t.enabled],
        }

    # ---- 页面可编辑配置 ---------------------------------------------------
    @api.get("/config")
    async def get_config():
        return st().cfg.public_dict()

    @api.put("/config")
    async def put_config(body: dict):
        cfg = st().cfg
        try:
            cfg.apply_edit(body)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"配置校验失败: {e}") from e
        cfg.save_to_file()
        st().gw.reload()  # base_url/model/api_key 变更后重建底层客户端
        log.info("配置已更新并持久化: %s",
                 [k for k, v in body.items() if isinstance(v, (dict, list))])
        # 通知所有在线客户端(桌宠窗口热更新形象/免打扰等)
        await st().hub.broadcast({"type": "config"})
        return {"ok": True, "config": cfg.public_dict()}

    # ---- 桌宠: 静态形象上传 → 自动抠背景/裁剪/归一 → 直接生效 ---------------
    _AVATAR_MIME = {"image/png", "image/jpeg", "image/webp"}

    @api.post("/pet/avatar")
    async def pet_avatar(file: UploadFile = File(...)):
        mime = (file.content_type or "").split(";")[0].strip().lower()
        if mime not in _AVATAR_MIME:
            raise HTTPException(415, f"不支持的图片格式: {mime or '未知'} (png/jpg/webp)")
        data = await file.read()
        if not data:
            raise HTTPException(400, "空文件")
        if len(data) > 20 * 1024 * 1024:
            raise HTTPException(413, "图片超过 20MB")
        from .pet_avatar import process_avatar
        sheet_bytes, out_mime = process_avatar(data)
        aid = hashlib.sha256(sheet_bytes).hexdigest()
        path = st().data_dir / "files" / aid[:2] / aid
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(sheet_bytes)
        async with st().sm() as s, s.begin():
            if await s.get(Attachment, aid) is None:
                s.add(Attachment(id=aid, mime=out_mime,
                                 size=len(sheet_bytes), path=str(path)))
        cfg = st().cfg
        cfg.apply_edit({"persona": {"avatar_id": aid}})
        cfg.save_to_file()
        # 桌宠窗口热更新新形象
        await st().hub.broadcast({"type": "config"})
        return {"ok": True, "id": aid}

    # ---- 桌宠: 上传动作视频 → 服务端自动抽帧/抠图/打包 → 直接生效 -----------
    @api.post("/pet/video")
    async def pet_video(file: UploadFile = File(...)):
        data = await file.read()
        if not data:
            raise HTTPException(400, "空文件")
        if len(data) > 100 * 1024 * 1024:
            raise HTTPException(413, "视频超过 100MB")
        suffix = (Path(file.filename or "").suffix or ".mp4").lower()
        if suffix not in (".mp4", ".mov", ".webm", ".avi", ".mkv", ".gif"):
            raise HTTPException(415, f"不支持的视频格式: {suffix}")
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / f"src{suffix}"
            src.write_bytes(data)
            try:
                from . import pet_sheet  # 懒加载: 仅桌宠素材管线需要 Pillow(optional extra)
                sheet_bytes, meta = pet_sheet.process(
                    src, Path(td), action="idle", size=192, fps=8,
                    max_frames=32, bg="auto")
            except pet_sheet.PipelineError as e:
                raise HTTPException(500, str(e)) from e
        # 图集入库(内容寻址, 复用附件表)
        aid = hashlib.sha256(sheet_bytes).hexdigest()
        path = st().data_dir / "files" / aid[:2] / aid
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(sheet_bytes)
        async with st().sm() as s, s.begin():
            if await s.get(Attachment, aid) is None:
                s.add(Attachment(id=aid, mime="image/webp",
                                 size=len(sheet_bytes), path=str(path)))
        cfg = st().cfg
        cfg.apply_edit({"persona": {
            "pet_sheet_id": aid, "pet_meta": json.dumps(meta, ensure_ascii=False)}})
        cfg.save_to_file()
        # 桌宠窗口热更新为新的动态形象
        await st().hub.broadcast({"type": "config"})
        return {"ok": True, "frames": meta["actions"][0]["frames"], "sheet_id": aid}

    @api.post("/settings/test")
    async def settings_test():
        s0 = st()
        if not s0.gw.configured:
            return {"ok": False, "error": "llm 未配置 (config.yaml → llm.api_key)"}
        try:
            reply = await s0.gw.complete(
                [{"role": "user", "content": "回复两个字: 在的"}])
            if s0.cfg.embedding_ready:
                emb = "ok" if await s0.gw.embed_one("测试") is not None else "失败(已回退关键词检索)"
            else:
                emb = "未启用"
            return {"ok": True, "reply": reply.strip()[:50], "embedding": emb}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)[:300]}

    # ---- sessions ------------------------------------------------------
    @api.get("/sessions")
    async def list_sessions():
        async with st().sm() as s:
            rows = (await s.execute(
                select(Session_).order_by(Session_.updated_at.desc()).limit(100))
            ).scalars().all()
        return [{"id": r.id, "title": r.title,
                 "updated_at": r.updated_at.isoformat()} for r in rows]

    @api.post("/sessions")
    async def create_session(body: dict):
        async with st().sm() as s, s.begin():
            sess = Session_(title=(body.get("title") or "新对话")[:120])
            s.add(sess)
            await s.flush()
            return {"id": sess.id, "title": sess.title}

    @api.delete("/sessions/{sid}")
    async def delete_session(sid: str):
        async with st().sm() as s, s.begin():
            sess = await s.get(Session_, sid)
            if sess is None:
                raise HTTPException(404)
            await s.delete(sess)  # messages 由外键 CASCADE 级联删除
        return {"ok": True}

    @api.get("/sessions/{sid}/messages")
    async def list_messages(sid: str):
        async with st().sm() as s:
            rows = (await s.execute(
                select(Message).where(Message.session_id == sid)
                .order_by(Message.created_at, Message.id).limit(500))).scalars().all()
        return [{"id": m.id, "role": m.role, "content": m.content,
                 "emotion": m.emotion, "attachments": m.attachments,
                 "created_at": m.created_at.isoformat(),
                 "meta": m.meta} for m in rows]

    # ---- chat (SSE) ----------------------------------------------------
    @api.post("/chat")
    async def chat(body: ChatBody):
        s0 = st()
        if not s0.gw.configured:
            raise HTTPException(400, "llm 未配置: 请编辑 config.yaml 填写 llm.api_key / model")
        if not body.content.strip() and not body.attachment_ids:
            raise HTTPException(400, "内容为空")

        atts = []
        if body.attachment_ids:
            async with s0.sm() as s:
                for aid in body.attachment_ids:
                    a = await s.get(Attachment, aid)
                    if a:
                        atts.append({"id": a.id, "mime": a.mime, "path": a.path,
                                     "name": f"附件 {a.id[:8]}"})

        sid = body.session_id
        if sid:
            async with s0.sm() as s:
                if await s.get(Session_, sid) is None:
                    sid = None
        if not sid:
            async with s0.sm() as s, s.begin():
                title = body.content.strip().replace("\n", " ")[:24] or "新对话"
                sess = Session_(title=title)
                s.add(sess)
                await s.flush()
                sid = sess.id

        async def gen():
            try:
                async for ev in s0.chat.stream_chat(sid, body.content, atts or None):
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            except Exception as e:  # noqa: BLE001
                log.exception("chat 流异常")
                yield f'data: {json.dumps({"type": "error", "message": str(e)[:300]}, ensure_ascii=False)}\n\n'

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache",
                                          "X-Accel-Buffering": "no"})

    # ---- tasks ----------------------------------------------------------
    def task_dict(t: Task) -> dict:
        return {"id": t.id, "title": t.title, "notes": t.notes, "status": t.status,
                "due_at": t.due_at.isoformat() if t.due_at else None,
                "snoozed_until": t.snoozed_until.isoformat() if t.snoozed_until else None,
                "created_at": t.created_at.isoformat()}

    @api.get("/tasks")
    async def list_tasks(status: str = "open"):
        async with st().sm() as s:
            q = select(Task).order_by(Task.due_at.is_(None), Task.due_at, Task.created_at).limit(200)
            if status != "all":
                q = q.where(Task.status == status)
            rows = (await s.execute(q)).scalars().all()
        return [task_dict(t) for t in rows]

    @api.post("/tasks")
    async def create_task(body: TaskBody):
        async with st().sm() as s, s.begin():
            t = Task(title=body.title, notes=body.notes, due_at=parse_due(body.due_at))
            s.add(t)
            await s.flush()
            return task_dict(t)

    @api.patch("/tasks/{tid}")
    async def update_task(tid: str, body: dict):
        async with st().sm() as s, s.begin():
            t = await s.get(Task, tid)
            if t is None:
                raise HTTPException(404)
            if "status" in body:
                if body["status"] in ("open", "done", "dropped"):
                    t.status = body["status"]
                t.completed_at = now() if t.status == "done" else None
            if "due_at" in body:
                t.due_at = parse_due(body.get("due_at"))
            if body.get("snooze_days") is not None:
                t.snoozed_until = now() + dt.timedelta(days=float(body["snooze_days"]))
            return task_dict(t)

    # ---- memories ---------------------------------------------------------
    @api.get("/memories")
    async def list_memories(q: str = "", limit: int = 50):
        eng = st().memory
        if q:
            hits = await eng.search(q, k=limit)
            items = [m for m, _ in hits]
        else:
            items = await eng.recent(limit=limit)
        return [{"id": m.id, "kind": m.kind, "content": m.content,
                 "updated_at": m.updated_at.isoformat()} for m in items]

    @api.delete("/memories/{mid}")
    async def delete_memory(mid: str):
        await st().memory.deactivate(mid)
        return {"ok": True}

    # ---- attachments --------------------------------------------------------
    # 同源 serving, 白名单防止上传 HTML/SVG 冒充附件造成存储型 XSS
    _MIME_OK_EXACT = {"text/plain", "application/pdf"}
    _MIME_OK_PREFIX = ("image/",)
    _MIME_DENY = {"image/svg+xml"}  # SVG 可携带脚本, 拒绝

    @api.post("/attachments")
    async def upload(file: UploadFile = File(...)):
        mime = (file.content_type or "").split(";")[0].strip().lower()
        if mime in _MIME_DENY or not (
                mime.startswith(_MIME_OK_PREFIX) or mime in _MIME_OK_EXACT):
            raise HTTPException(415, f"不支持的附件类型: {mime or '未知'} (仅支持图片(不含SVG)/txt/pdf)")
        data = await file.read()
        if len(data) > 20 * 1024 * 1024:
            raise HTTPException(413, "文件超过 20MB")
        if not data:
            raise HTTPException(400, "空文件")
        aid = hashlib.sha256(data).hexdigest()
        path = st().data_dir / "files" / aid[:2] / aid
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(data)
        async with st().sm() as s, s.begin():
            if await s.get(Attachment, aid) is None:
                s.add(Attachment(id=aid, mime=mime,
                                 size=len(data), path=str(path)))
        return {"id": aid, "name": file.filename, "mime": mime, "size": len(data)}

    @api.get("/files/{aid}")
    async def get_file(aid: str):
        async with st().sm() as s:
            a = await s.get(Attachment, aid)
        if a is None or not Path(a.path).exists():
            raise HTTPException(404)
        return FileResponse(a.path, media_type=a.mime,
                            headers={"X-Content-Type-Options": "nosniff"})

    app.include_router(api)

    # ---- WebSocket 推送通道(客户端长连, 触发器/提醒直达) ----------------------
    @app.websocket("/ws")
    async def ws_route(websocket: WebSocket):
        cfg_now: Config = app.state.cfg
        await ws_endpoint(websocket, st().hub, cfg_now.auth.tokens)

    # ---- 静态客户端 -----------------------------------------------------------
    web_dir = Path(__file__).resolve().parent.parent / "web"
    if web_dir.exists():
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")

    return app
