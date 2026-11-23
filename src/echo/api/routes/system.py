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
                # 图片理解的实际生效模型: 专用视觉模型, 未配则主模型(原生多模态)
                "vision": cfg.llm.vision_model or cfg.llm.model},
        "embedding": {"enabled": cfg.embedding_ready, "model": cfg.embedding.model},
        "auth_required": bool(cfg.auth.tokens),
        "counts": {"messages": n_msg, "memories": n_mem, "open_tasks": n_task},
        "usage": dict(st.gw.usage),  # 进程启动以来累计
        "triggers_enabled": [t.name for t in cfg.triggers if t.enabled],
    }


@router.post("/settings/test")
async def settings_test(body: dict | None = None, st: AppState = Depends(get_state)):
    """连通性自测: 不带参数测当前已保存配置; 带 llm 字段可测表单里还没保存的值
    (api_key 留空时回退已保存密钥 —— 与"留空不修改"语义一致)."""
    llm = (body or {}).get("llm") or {}
    base_url = (llm.get("base_url") or st.cfg.llm.base_url or "").strip()
    model = (llm.get("model") or st.cfg.llm.model or "").strip()
    api_key = llm.get("api_key") or st.cfg.llm.api_key or ""
    missing = "/".join(n for n, v in (("地址", base_url), ("模型", model), ("密钥", api_key)) if not v)
    if missing:
        return {"ok": False, "error": f"{missing} 未填"}
    try:
        # 直接起一次性客户端测表单值, 不动正在服务的网关(测的是"还没保存"的配置)
        from openai import AsyncOpenAI

        client = AsyncOpenAI(base_url=base_url, api_key=api_key, timeout=15.0, max_retries=1)
        r = await client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "回复两个字: 在的"}],
            max_tokens=2048,  # 思考模型先烧思考 token, 给足余量
        )
        reply = (r.choices[0].message.content or "").strip()[:50] or "(空回复)"
        return {"ok": True, "reply": reply}
    except Exception as e:  # noqa: BLE001 错误原文就是用户最需要的诊断信息
        return {"ok": False, "error": str(e)[:300]}
