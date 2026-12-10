"""记忆路由: 列表/检索/确认/存疑/修改/删除/来源反查.

列表默认只返回现行有效记忆; include_expired=1 连同已失效的一起返回(T30 历史审计)。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ...db import Message, Session_
from ..deps import get_state
from ..state import AppState

router = APIRouter()


def _mem_dict(m) -> dict:
    return {"id": m.id, "kind": m.kind, "content": m.content,
            "importance": m.importance,
            "status": getattr(m, "status", "unconfirmed"),
            "created_by": getattr(m, "created_by", "extract"),
            "mention_count": getattr(m, "mention_count", 1) or 1,
            "shelve_count": getattr(m, "shelve_count", 0) or 0,
            "confidence": round(getattr(m, "confidence", None) or 0.8, 2),
            "valid_from": m.valid_from.isoformat() if getattr(m, "valid_from", None) else None,
            "valid_until": m.valid_until.isoformat() if getattr(m, "valid_until", None) else None,
            "supersedes_id": getattr(m, "supersedes_id", None),
            "last_confirmed_at": (m.last_confirmed_at.isoformat()
                                  if getattr(m, "last_confirmed_at", None) else None),
            "recall_count": getattr(m, "recall_count", 0) or 0,
            "last_recalled_at": (m.last_recalled_at.isoformat()
                                 if getattr(m, "last_recalled_at", None) else None),
            "updated_at": m.updated_at.isoformat()}


@router.get("/memories")
async def list_memories(q: str = "", limit: int = 50, kind: str = "",
                        include_expired: bool = False, status: str = "",
                        st: AppState = Depends(get_state)):
    eng = st.memory
    limit = min(max(limit, 1), 200)  # 钳制: SQLite LIMIT 负数 = 不限量, 防误传拖垮列表
    if q:
        hits = await eng.search(q, k=limit, include_expired=include_expired)
        items = [m for m, _ in hits]
        if status:  # 搜索也尊重状态过滤(如只在"已放下"里搜)
            items = [m for m in items
                     if (getattr(m, "status", "") or "") == status]
    else:
        items = await eng.recent(limit=limit, kind=kind or None,
                                 include_expired=include_expired,
                                 status=status or None)
    return [_mem_dict(m) for m in items]


@router.get("/memories/embedding_status")
async def embedding_status(st: AppState = Depends(get_state)):
    """向量健康(T39/T58): 换 embedding 模型后旧向量不可比, 或中途才配置 embedding 时历史
    记忆没有向量, 这里给出待补齐条数(mismatch = 缺失或指纹不符; mem0 目录层不存向量, 只计指纹).

    后台任务(lifespan 启动)会自动分批补齐并写日志进度; mismatch>0 期间这部分
    记忆暂不参与向量检索(FTS/LIKE 照常), 不静默也不阻塞启动。
    """
    return {"model": st.cfg.embedding.model or "",
            "mismatch": await st.memory.embedding_mismatch()}


@router.post("/memories/{mid}/confirm")
async def confirm_memory(mid: str, st: AppState = Depends(get_state)):
    """用户确认记忆属实: 刷 last_confirmed_at + 置信度微升(T30 面板 ✓/T38 对话内徽章)."""
    m = await st.memory.by_ref(mid)
    if not m:
        return {"ok": False, "error": "记忆不存在"}
    await st.memory.confirm(m.id)  # by_ref 可能解析出短前缀 → 后续操作用完整 id
    return {"ok": True}


@router.post("/memories/{mid}/unsure")
async def unsure_memory(mid: str, st: AppState = Depends(get_state)):
    """用户存疑: 降权保留不删除(T30 面板 ?/T38 对话内徽章)."""
    m = await st.memory.by_ref(mid)
    if not m:
        return {"ok": False, "error": "记忆不存在"}
    await st.memory.unsure(m.id)
    return {"ok": True}


@router.post("/memories/{mid}/shelve")
async def shelve_memory(mid: str, st: AppState = Depends(get_state)):
    """放下一个意图(T34): 降一档; 连续放下≥2次自动搁置, 退出简报/Today/复活点名."""
    m = await st.memory.by_ref(mid)
    if not m:
        return {"ok": False, "error": "记忆不存在"}
    result = await st.memory.shelve(m.id)
    return {"ok": True, **result}


@router.post("/memories/{mid}/revive")
async def revive_memory(mid: str, st: AppState = Depends(get_state)):
    """仍想做(T34): 复活(可能已搁置的)意图——算一次确认+提及, 重新进入点名."""
    m = await st.memory.by_ref(mid)
    if not m:
        return {"ok": False, "error": "记忆不存在"}
    result = await st.memory.revive(m.id)
    return {"ok": True, **result}


class MemoryPatch(BaseModel):
    content: str | None = Field(default=None, max_length=8000)
    kind: str | None = None
    importance: int | None = Field(default=None, ge=1, le=9)
    status: str | None = None


_STATUS_CHOICES = ("unconfirmed", "confirmed", "corrected", "rejected", "unsure", "shelved")


@router.patch("/memories/{mid}")
async def edit_memory(mid: str, patch: MemoryPatch,
                      st: AppState = Depends(get_state)):
    """人工修正记忆(T30 面板 ✎): AI 犯错后用户直接改对; 改内容即标 corrected."""
    if patch.content is not None and not patch.content.strip():
        return {"ok": False, "error": "内容不能为空"}
    if patch.status is not None and patch.status not in _STATUS_CHOICES:
        return {"ok": False, "error": f"非法 status: {patch.status}"}  # 不静默丢弃: 调用方须知道没改成功
    m = await st.memory.by_ref(mid)
    if not m:
        return {"ok": False, "error": "记忆不存在"}
    if patch.content is not None:
        await st.memory.update_content(m.id, patch.content.strip(), set_status="corrected")
    await st.memory.update_meta(m.id, kind=patch.kind, importance=patch.importance,
                                status=patch.status)
    return {"ok": True}


@router.delete("/memories/{mid}")
async def delete_memory(mid: str, st: AppState = Depends(get_state)):
    m = await st.memory.by_ref(mid)
    if not m:
        return {"ok": False, "error": "记忆不存在"}
    await st.memory.deactivate(m.id)
    return {"ok": True}


@router.get("/memories/{mid}/chain")
async def memory_chain(mid: str, st: AppState = Depends(get_state)):
    """取代链时间线(T27/T30): "我是不是一直想做这个"——从首次出现到现行的全部版本.

    返回按时间正序的成员(旧→新), 每项带生效区间与状态; 单条记忆返回长度 1。
    """
    m = await st.memory.by_ref(mid)
    if not m:
        return {"ok": False, "error": "记忆不存在"}
    members = await st.memory.chain(m.id)
    return {"ok": True, "chain": [_mem_dict(m) for m in members]}


@router.get("/memories/{mid}/source")
async def memory_source(mid: str, st: AppState = Depends(get_state)):
    """按 source_message_id 反查来源会话与消息(T30 审计: 一键跳回原对话)."""
    m = await st.memory.by_ref(mid)
    if not m or not m.source_message_id:
        return {"ok": False, "error": "该记忆没有来源消息"}
    async with st.sm() as s:
        msg = await s.get(Message, m.source_message_id)
        if not msg:
            return {"ok": False, "error": "来源消息已不存在"}
        sess = await s.get(Session_, msg.session_id)
    snippet = msg.content[:120]
    return {"ok": True, "session_id": msg.session_id,
            "session_title": sess.title if sess else "已删除的会话",
            "message_time": msg.created_at.isoformat() if msg.created_at else None,
            "snippet": snippet}
