"""桌宠路由: 静态形象上传 / 动作视频→精灵图管线.

图像/视频处理依赖 Pillow(optional extra `pet`), 懒加载——核心运行时装不上也不影响。
"""
from __future__ import annotations

import hashlib
import json

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from ...db import Attachment
from ..deps import get_state
from ..state import AppState

router = APIRouter()

_AVATAR_MIME = {"image/png", "image/jpeg", "image/webp"}


@router.post("/pet/avatar")
async def pet_avatar(file: UploadFile = File(...), st: AppState = Depends(get_state)):
    mime = (file.content_type or "").split(";")[0].strip().lower()
    if mime not in _AVATAR_MIME:
        raise HTTPException(415, f"不支持的图片格式: {mime or '未知'} (png/jpg/webp)")
    data = await file.read()
    if not data:
        raise HTTPException(400, "空文件")
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(413, "图片超过 20MB")
    from ...pet.avatar import process_avatar
    sheet_bytes, out_mime = process_avatar(data)
    aid = hashlib.sha256(sheet_bytes).hexdigest()
    path = st.data_dir / "files" / aid[:2] / aid
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(sheet_bytes)
    async with st.sm() as s, s.begin():
        if await s.get(Attachment, aid) is None:
            s.add(Attachment(id=aid, mime=out_mime,
                             size=len(sheet_bytes), path=str(path)))
    cfg = st.cfg
    cfg.apply_edit({"persona": {"avatar_id": aid}})
    cfg.save_to_file()
    # 桌宠窗口热更新新形象
    await st.hub.broadcast({"type": "config"})
    return {"ok": True, "id": aid}


@router.post("/pet/video")
async def pet_video(file: UploadFile = File(...), st: AppState = Depends(get_state)):
    data = await file.read()
    if not data:
        raise HTTPException(400, "空文件")
    if len(data) > 100 * 1024 * 1024:
        raise HTTPException(413, "视频超过 100MB")
    from pathlib import Path
    suffix = (Path(file.filename or "").suffix or ".mp4").lower()
    if suffix not in (".mp4", ".mov", ".webm", ".avi", ".mkv", ".gif"):
        raise HTTPException(415, f"不支持的视频格式: {suffix}")
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / f"src{suffix}"
        src.write_bytes(data)
        try:
            from ...pet import sheet as pet_sheet  # 懒加载: 仅素材管线需要 Pillow
            sheet_bytes, meta = pet_sheet.process(
                src, Path(td), action="idle", size=192, fps=8,
                max_frames=32, bg="auto")
        except Exception as e:  # noqa: BLE001
            raise HTTPException(500, f"精灵图生成失败: {e}") from e
    # 图集入库(内容寻址, 复用附件表)
    aid = hashlib.sha256(sheet_bytes).hexdigest()
    path = st.data_dir / "files" / aid[:2] / aid
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(sheet_bytes)
    async with st.sm() as s, s.begin():
        if await s.get(Attachment, aid) is None:
            s.add(Attachment(id=aid, mime="image/webp",
                             size=len(sheet_bytes), path=str(path)))
    cfg = st.cfg
    cfg.apply_edit({"persona": {
        "pet_sheet_id": aid, "pet_meta": json.dumps(meta, ensure_ascii=False)}})
    cfg.save_to_file()
    # 桌宠窗口热更新为新的动态形象
    await st.hub.broadcast({"type": "config"})
    return {"ok": True, "frames": meta["actions"][0]["frames"], "sheet_id": aid}
