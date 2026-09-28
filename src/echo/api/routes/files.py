"""附件路由: 上传(内容寻址) 与同源文件服务.

白名单防止上传 HTML/SVG 冒充附件造成存储型 XSS; SVG 可携带脚本, 拒绝。
"""
from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from ...db import Attachment
from ..deps import get_state
from ..state import AppState

router = APIRouter()

_MIME_OK_EXACT = {"text/plain", "application/pdf"}
_MIME_OK_PREFIX = ("image/",)
_MIME_DENY = {"image/svg+xml"}


@router.post("/attachments")
async def upload(file: UploadFile = File(...), st: AppState = Depends(get_state)):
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
    path = st.data_dir / "files" / aid[:2] / aid
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        # 20MB 写盘不进事件循环: 同步 write 会把所有在飞的 SSE/WS 卡一拍
        await asyncio.to_thread(path.write_bytes, data)
    async with st.sm() as s, s.begin():
        if await s.get(Attachment, aid) is None:
            s.add(Attachment(id=aid, mime=mime,
                             size=len(data), path=str(path)))
    return {"id": aid, "name": file.filename, "mime": mime, "size": len(data)}


@router.get("/files/{aid}")
async def get_file(aid: str, st: AppState = Depends(get_state)):
    async with st.sm() as s:
        a = await s.get(Attachment, aid)
    if a is None or not Path(a.path).exists():
        raise HTTPException(404)
    return FileResponse(a.path, media_type=a.mime,
                        headers={"X-Content-Type-Options": "nosniff"})
