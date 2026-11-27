"""WebSocket 推送通道: 客户端长连接, 服务端主动事件广播(trigger 等).

事件协议(JSON 文本):
  {"type":"hello","connections":N}              连接建立
  {"type":"trigger","name":...,"content":...}   触发器主动消息
  {"type":"change","kinds":[...]}               数据变更广播(tasks/events/memories/sessions, 见 changes.py)
  "ping" / "pong"                               心跳(服务端30s发ping, 客户端回pong)
"""
from __future__ import annotations

import asyncio
import json
import logging

from fastapi import WebSocket, WebSocketDisconnect

from .deps import token_matches
from .origin import origin_allowed

log = logging.getLogger("echo.ws")

HEARTBEAT_SECONDS = 30
SEND_TIMEOUT = 5  # 广播单连接时限(秒): 半死连接的 send 可能永不返回, 不限时会把调度循环卡死


class Hub:
    """已连接客户端集合与广播. 单连接故障不影响其它."""

    def __init__(self) -> None:
        self._conns: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._conns.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._conns.discard(ws)

    @property
    def count(self) -> int:
        return len(self._conns)

    async def broadcast(self, event: dict) -> int:
        """向所有连接广播事件, 返回送达数; 失败/超时连接随即摘除."""
        sent = 0
        for ws in list(self._conns):
            try:
                # 半死连接(移动端切后台/接收窗口耗尽)的 send 可能长时间不返回,
                # 不限时会把调度循环卡死、hub.count 虚高 → 限时视同故障摘除
                await asyncio.wait_for(
                    ws.send_text(json.dumps(event, ensure_ascii=False)), SEND_TIMEOUT)
                sent += 1
            except Exception:  # noqa: BLE001
                self.disconnect(ws)
        return sent


async def ws_endpoint(websocket: WebSocket, hub: Hub, tokens: list[str]) -> None:
    """鉴权: 启用 auth.tokens 时必须带 ?token=(与 HTTP 同一令牌表).

    WS 握手不受 CORS 约束, 所以无 token 时也要挡掉跨站来源:
    否则任何网页都能连上来, 把带待办标题/提醒内容的推送全收走。
    """
    token = websocket.query_params.get("token", "")
    if tokens and not token_matches(token, tokens):
        await websocket.close(code=4401, reason="无效令牌")
        return
    if not tokens and not origin_allowed(
            websocket.headers.get("origin", ""), websocket.headers.get("host", "")):
        await websocket.close(code=4403, reason="免令牌模式仅接受同源连接")
        return
    await hub.connect(websocket)
    log.info("WS 客户端接入, 当前连接数: %d", hub.count)

    async def heartbeat() -> None:
        try:
            while True:
                await asyncio.sleep(HEARTBEAT_SECONDS)
                await websocket.send_text("ping")  # 发不出去(连接已死)会抛异常
        except asyncio.CancelledError:
            raise
        except Exception:
            # 心跳发不出去 = 连接已半死。必须主动收场让 receive 退出、hub 摘除:
            # 只让本任务带着异常死掉的话, receive 还挂在收, 半死连接会一直
            # 虚增 hub.count, 直到恰好有一次广播撞上才被摘掉。
            try:
                await websocket.close()
            except Exception:  # noqa: BLE001 - TCP 已死, close 失败也无能为力
                pass

    hb = asyncio.create_task(heartbeat())
    try:
        await websocket.send_text(json.dumps(
            {"type": "hello", "connections": hub.count}, ensure_ascii=False))
        while True:
            raw = await websocket.receive_text()
            if raw == "ping":
                await websocket.send_text("pong")
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        hb.cancel()
        hub.disconnect(websocket)
        log.info("WS 客户端断开, 当前连接数: %d", hub.count)
