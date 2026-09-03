"""HTTP 接口层: FastAPI 应用与路由.

路由只做"协议翻译"(HTTP ↔ 服务调用), 业务编排在 services/, 模型交互在 agent/。
结构:
- app.py      create_app: 装配/生命周期/鉴权/静态托管
- state.py    AppState: 共享服务实例
- deps.py     依赖注入(状态/配置/鉴权)
- ws.py       WebSocket 推送通道
- routes/     按资源拆分的路由模块
"""
from .app import create_app

__all__ = ["create_app"]
