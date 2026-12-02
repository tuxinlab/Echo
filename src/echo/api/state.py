"""应用状态: 一次构建、全路由共享的服务实例集合."""
from __future__ import annotations

import asyncio
from pathlib import Path

from ..config import Config
from ..db import build_engine, make_sessionmaker
from ..llm import LLMGateway
from ..memory import create_memory_backend
from ..services.chat import ChatService
from .changes import ChangeFeed
from .ws import Hub


class AppState:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.data_dir = Path(cfg.storage.data_dir).resolve()
        (self.data_dir / "files").mkdir(parents=True, exist_ok=True)
        self.engine = build_engine(self.data_dir / "echo.db")
        self.sm = make_sessionmaker(self.engine)
        self.gw = LLMGateway(cfg)
        # 走工厂: config.memory.backend 决定 local / mem0(唯一切换点)
        self.memory = create_memory_backend(cfg, self.gw, self.sm)
        # hub 先于 chat: 捏宠工具(design_pet)要经 ChatService 拿到 hub 广播热切换(T51)
        self.hub = Hub()  # WebSocket 推送
        self.chat = ChatService(cfg, self.gw, self.memory, self.sm, hub=self.hub)
        self.changes = ChangeFeed(self.hub)  # 表写入提交 → 广播 change 事件(生命周期里挂到引擎上)
        self.warm: asyncio.Task | None = None  # 桌宠抠图模型后台预热句柄(持引用防被 GC)
