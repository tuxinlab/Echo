"""桌宠路由: 静态形象上传 / 动作视频→多动作精灵图管线.

图像/视频处理依赖 Pillow(optional extra `pet`), 懒加载——核心运行时装不上也不影响。
自定义动态宠物流程: 用户拿自己照片+页面提示词去图生视频平台,
按动作(待机/走路/互动)各生成一段白底视频分别上传, 后台合并成一套精灵表。

管线是分钟级 CPU 活(ffmpeg 抽帧 + 逐帧抠图), 必须离开事件循环:
单进程 asyncio 里直接调它, 对话/推送/调度会跟着一起冻住。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from ...db import Attachment
from ..deps import get_state
from ..state import AppState

router = APIRouter()

_AVATAR_MIME = {"image/png", "image/jpeg", "image/webp"}
_VIDEO_SUFFIX = (".mp4", ".mov", ".webm", ".avi", ".mkv", ".gif")
# 四动作与桌宠行为状态机对应: idle 必选(缺失则只存视频不生效), 其余可选
# (须与 pet.sheet.ACTION_ORDER 保持同步: idle/wander/run/click)
_ACTIONS = ("idle", "wander", "run", "click")


def _save_attachment(st: AppState, data: bytes, mime: str) -> str:
    aid = hashlib.sha256(data).hexdigest()
    path = st.data_dir / "files" / aid[:2] / aid
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(data)
    return aid


async def _add_attachment(st: AppState, aid: str, mime: str, size: int) -> None:
    async with st.sm() as s, s.begin():
        if await s.get(Attachment, aid) is None:
            s.add(Attachment(id=aid, mime=mime, size=size,
                             path=str(st.data_dir / "files" / aid[:2] / aid)))


def _stored_videos(st: AppState) -> dict[str, Path]:
    """已上传的原始动作视频: data/pet_custom/<action>.<ext>."""
    vdir = st.data_dir / "pet_custom"
    if not vdir.exists():
        return {}
    return {p.stem: p for p in vdir.iterdir()
            if p.is_file() and p.stem in _ACTIONS}


@router.get("/pet/prompts")
async def pet_prompts():
    """五段式图生视频提示词(T51): 唯一真相源在 src/echo/pet/prompts.py,
    设置页与 draft_pet_prompt 工具共用这一份, 不再前端硬编码。"""
    from ...pet.prompts import PET_PROMPTS
    return {"ok": True, "prompts": PET_PROMPTS}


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
    sheet_bytes, out_mime = await asyncio.to_thread(process_avatar, data)
    aid = _save_attachment(st, sheet_bytes, out_mime)
    await _add_attachment(st, aid, out_mime, len(sheet_bytes))
    cfg = st.cfg
    cfg.apply_edit({"persona": {"avatar_id": aid}})
    cfg.save_to_file()
    # 桌宠窗口热更新新形象
    await st.hub.broadcast({"type": "config"})
    return {"ok": True, "id": aid}


@router.post("/pet/video")
async def pet_video(file: UploadFile = File(...), action: str = Form("idle"),
                    st: AppState = Depends(get_state)):
    """上传一个动作的视频 → 与已上传的其它动作合并重建精灵表.

    idle(待机)为必选动作: 缺它时视频先保存, 传齐待机后一次性生效。"""
    if action not in _ACTIONS:
        raise HTTPException(400, f"未知动作: {action} (可选: {'/'.join(_ACTIONS)})")
    data = await file.read()
    if not data:
        raise HTTPException(400, "空文件")
    if len(data) > 100 * 1024 * 1024:
        raise HTTPException(413, "视频超过 100MB")
    suffix = (Path(file.filename or "").suffix or ".mp4").lower()
    if suffix not in _VIDEO_SUFFIX:
        raise HTTPException(415, f"不支持的视频格式: {suffix}")
    # 原始视频落盘(每次上传全量重建, 便于跨动作对齐)
    vdir = st.data_dir / "pet_custom"
    vdir.mkdir(parents=True, exist_ok=True)
    for old in vdir.glob(f"{action}.*"):
        old.unlink()
    # 100MB 视频同步落盘会把事件循环卡住数百毫秒到秒级(HDD/网络盘更久)
    await asyncio.to_thread((vdir / f"{action}{suffix}").write_bytes, data)
    try:
        import tempfile

        from ...pet import sheet as pet_sheet  # 懒加载
        videos = _stored_videos(st)
        with tempfile.TemporaryDirectory() as td:
            sheet_bytes, meta = await asyncio.to_thread(
                pet_sheet.process_multi, videos, Path(td),
                size=192, fps=8, max_frames=32, bg="auto")
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"精灵图生成失败: {e}") from e
    if "idle" not in videos:
        await st.hub.broadcast({"type": "config"})
        return {"ok": True, "applied": False, "actions": sorted(videos),
                "message": "已保存, 上传「待机」视频后一并生效"}
    aid = _save_attachment(st, sheet_bytes, "image/webp")
    await _add_attachment(st, aid, "image/webp", len(sheet_bytes))
    cfg = st.cfg
    cfg.apply_edit({"persona": {
        "pet_sheet_id": aid, "pet_meta": json.dumps(meta, ensure_ascii=False)}})
    cfg.save_to_file()
    # 桌宠窗口热更新为新的动态形象
    await st.hub.broadcast({"type": "config"})
    return {"ok": True, "applied": True, "sheet_id": aid,
            "actions": {a["name"]: a["frames"] for a in meta["actions"]}}


@router.delete("/pet/video")
async def pet_video_reset(action: str | None = None,
                          st: AppState = Depends(get_state)):
    """清除动作视频: 指定 action 删单个(并重建), 不指定则全部清空并回退静态."""
    vdir = st.data_dir / "pet_custom"
    if action is not None and action in _ACTIONS:
        for old in vdir.glob(f"{action}.*"):
            old.unlink()
    elif action is None:
        if vdir.exists():
            for p in vdir.iterdir():
                p.unlink()
    else:
        raise HTTPException(400, f"未知动作: {action}")
    cfg = st.cfg
    videos = _stored_videos(st)
    if not videos or "idle" not in videos:
        cfg.apply_edit({"persona": {"pet_sheet_id": "", "pet_meta": ""}})
        cfg.save_to_file()
        await st.hub.broadcast({"type": "config"})
        return {"ok": True, "applied": False, "actions": sorted(videos)}
    import tempfile

    from ...pet import sheet as pet_sheet
    with tempfile.TemporaryDirectory() as td:
        sheet_bytes, meta = await asyncio.to_thread(
            pet_sheet.process_multi, videos, Path(td),
            size=192, fps=8, max_frames=32, bg="auto")
    aid = _save_attachment(st, sheet_bytes, "image/webp")
    await _add_attachment(st, aid, "image/webp", len(sheet_bytes))
    cfg.apply_edit({"persona": {
        "pet_sheet_id": aid, "pet_meta": json.dumps(meta, ensure_ascii=False)}})
    cfg.save_to_file()
    await st.hub.broadcast({"type": "config"})
    return {"ok": True, "applied": True, "sheet_id": aid,
            "actions": {a["name"]: a["frames"] for a in meta["actions"]}}
