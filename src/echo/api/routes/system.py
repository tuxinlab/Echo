"""系统路由: 健康检查 / 概览统计 / 连通性自测."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select

from ... import __version__
from ...db import Memory, Message, Task
from ..deps import get_state
from ..state import AppState

router = APIRouter()


@router.get("/health")
async def health():
    return {"ok": True, "version": __version__}


@router.get("/settings")
async def settings(st: AppState = Depends(get_state)):
    cfg = st.cfg
    async with st.sm() as s:
        n_msg = (await s.execute(select(func.count(Message.id)))).scalar()
        n_mem = (await s.execute(
            select(func.count(Memory.id)).where(Memory.active))).scalar()
        n_task = (await s.execute(
            select(func.count(Task.id)).where(Task.status == "open"))).scalar()
    return {
        "version": __version__,
        "llm": {"configured": st.gw.configured, "model": cfg.llm.model,
                "vision": bool(cfg.llm.vision_model)},
        "embedding": {"enabled": cfg.embedding_ready, "model": cfg.embedding.model},
        "auth_required": bool(cfg.auth.tokens),
        "counts": {"messages": n_msg, "memories": n_mem, "open_tasks": n_task},
        "usage": dict(st.gw.usage),  # 进程启动以来累计
        "triggers_enabled": [t.name for t in cfg.triggers if t.enabled],
    }


@router.post("/settings/test")
async def settings_test(st: AppState = Depends(get_state)):
    if not st.gw.configured:
        return {"ok": False, "error": "llm 未配置 (config.yaml → llm.api_key)"}
    try:
        reply = await st.gw.complete(
            [{"role": "user", "content": "回复两个字: 在的"}])
        if st.cfg.embedding_ready:
            emb = "ok" if await st.gw.embed_one("测试") is not None else "失败(已回退关键词检索)"
        else:
            emb = "未启用"
        return {"ok": True, "reply": reply.strip()[:50], "embedding": emb}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:300]}
