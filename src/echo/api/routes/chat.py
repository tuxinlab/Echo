"""对话路由: SSE 流式聊天."""
from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ...db import Attachment, Session_
from ..deps import get_state
from ..state import AppState

log = logging.getLogger("echo.api.chat")

router = APIRouter()


class ChatBody(BaseModel):
    session_id: str | None = None
    # 100k 字 ≈ 一篇长文: 超长内容会整条落库、拼进 prompt 并烧 LLM 账单
    content: str = Field(min_length=0, max_length=100_000)
    # 元素必须是字符串 id: 传对象/嵌套数组给 s.get 会直接 500; 数量钳住防批量探测
    attachment_ids: list[str] = Field(default_factory=list, max_length=10)


# SSE 流 = LLM 长连接: 不限并发的话, 一脚本就能同时开几十条烧穿配额
_chat_sem = asyncio.Semaphore(4)

# T49 AI 干活演出: 相位变化才向 WS 广播 agent_status(桌宠"正在思考/用工具"的推模型,
# 参考 KuroCat —— 状态由业务方主动推, 而非各端轮询)。asyncio.Task 无引用可能被 GC,
# 模块级集合持引用直到完成(官方推荐做法)。
_PHASE_END = {"final", "done", "error"}
_bg_tasks: set[asyncio.Task] = set()


def _agent_phase(ev: dict) -> tuple[str, str] | None:
    """从 SSE 事件提取桌宠关心的相位; 返回 (phase, 工具名), 无关事件返回 None."""
    t = ev.get("type")
    if t == "tool":
        return ("tool", ev.get("name", ""))
    if t in _PHASE_END:
        return ("idle", "")
    if t in ("status", "delta", "emotion"):
        return ("thinking", "")
    return None


def _broadcast_status(st: AppState, phase: str, name: str) -> None:
    t = asyncio.create_task(st.hub.broadcast({"type": "agent_status", "phase": phase, "name": name}))
    _bg_tasks.add(t)
    t.add_done_callback(_bg_tasks.discard)


@router.post("/chat")
async def chat(body: ChatBody, st: AppState = Depends(get_state)):
    if not st.gw.configured:
        raise HTTPException(400, "llm 未配置: 请编辑 config.yaml 填写 llm.api_key / model")
    if not body.content.strip() and not body.attachment_ids:
        raise HTTPException(400, "内容为空")
    if _chat_sem.locked():   # 已有 4 条流在跑: 排队没有意义(用户等不起), 明确回忙
        raise HTTPException(429, "已有 4 条回复在生成, 请稍候再发")
    atts = []
    if body.attachment_ids:
        async with st.sm() as s:
            for aid in body.attachment_ids:
                a = await s.get(Attachment, aid)
                if a:
                    atts.append({"id": a.id, "mime": a.mime, "path": a.path,
                                 "name": f"附件 {a.id[:8]}"})

    sid = body.session_id
    title = ""
    if sid:
        async with st.sm() as s:
            sess = await s.get(Session_, sid)
            if sess is None:
                sid = None   # 幽灵会话 id: 当作新开处理, 下面照常建
            else:
                title = sess.title
    if not sid:
        async with st.sm() as s, s.begin():
            title = body.content.strip().replace("\n", " ")[:24] or "新对话"
            sess = Session_(title=title)
            s.add(sess)
            await s.flush()
            sid = sess.id

    async def gen():
        # 信号量必须覆盖整个流的生命周期(不是本函数: 函数 return 时 body 还没开始迭代)
        await _chat_sem.acquire()
        last_phase = ""
        try:
            try:
                async for ev in st.chat.stream_chat(sid, body.content, atts or None,
                                                    session_title=title):
                    ph = _agent_phase(ev)
                    if ph and ph[0] != last_phase:
                        last_phase = ph[0]
                        _broadcast_status(st, ph[0], ph[1])
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            except Exception as e:  # noqa: BLE001
                log.exception("chat 流异常")
                yield f'data: {json.dumps({"type": "error", "message": str(e)[:300]}, ensure_ascii=False)}\n\n'
        finally:
            _chat_sem.release()
            # 异常/客户端断开退出也要收掉"干活中"的状态, 不然桌宠永远挂着思考中
            if last_phase and last_phase != "idle":
                _broadcast_status(st, "idle", "")

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})
