"""对话路由: SSE 流式聊天."""
from __future__ import annotations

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
    content: str = Field(min_length=0)
    # 元素必须是字符串 id: 传对象/嵌套数组给 s.get 会直接 500; 数量钳住防批量探测
    attachment_ids: list[str] = Field(default_factory=list, max_length=10)


@router.post("/chat")
async def chat(body: ChatBody, st: AppState = Depends(get_state)):
    if not st.gw.configured:
        raise HTTPException(400, "llm 未配置: 请编辑 config.yaml 填写 llm.api_key / model")
    if not body.content.strip() and not body.attachment_ids:
        raise HTTPException(400, "内容为空")

    atts = []
    if body.attachment_ids:
        async with st.sm() as s:
            for aid in body.attachment_ids:
                a = await s.get(Attachment, aid)
                if a:
                    atts.append({"id": a.id, "mime": a.mime, "path": a.path,
                                 "name": f"附件 {a.id[:8]}"})

    sid = body.session_id
    if sid:
        async with st.sm() as s:
            if await s.get(Session_, sid) is None:
                sid = None
    if not sid:
        async with st.sm() as s, s.begin():
            title = body.content.strip().replace("\n", " ")[:24] or "新对话"
            sess = Session_(title=title)
            s.add(sess)
            await s.flush()
            sid = sess.id

    async def gen():
        try:
            async for ev in st.chat.stream_chat(sid, body.content, atts or None):
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except Exception as e:  # noqa: BLE001
            log.exception("chat 流异常")
            yield f'data: {json.dumps({"type": "error", "message": str(e)[:300]}, ensure_ascii=False)}\n\n'

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})
