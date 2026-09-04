"""记忆路由: 列表/检索/删除."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from ..deps import get_state
from ..state import AppState

router = APIRouter()


@router.get("/memories")
async def list_memories(q: str = "", limit: int = 50, kind: str = "",
                        st: AppState = Depends(get_state)):
    eng = st.memory
    if q:
        hits = await eng.search(q, k=limit)
        items = [m for m, _ in hits]
    else:
        items = await eng.recent(limit=limit, kind=kind or None)
    return [{"id": m.id, "kind": m.kind, "content": m.content,
             "updated_at": m.updated_at.isoformat()} for m in items]


@router.delete("/memories/{mid}")
async def delete_memory(mid: str, st: AppState = Depends(get_state)):
    await st.memory.deactivate(mid)
    return {"ok": True}
