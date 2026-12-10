"""mem0 记忆后端: mem0 做语义大脑, 本地 SQLite 做目录账本.

分工:
- 语义层  mem0 AsyncMemory —— 抽取/合并裁决/向量存储(Qdrant local 模式, 落盘 data/qdrant)
- 目录层  memories 表(经内置 MemoryEngine 维护) —— UI 列表/画像注入/FTS 关键词回退/重排元数据

一致性约定: 双边同步写; 语义层删除真删, 目录层一律"停用"(保留历史审计)。
检索: mem0 向量召回 → 目录元数据(时近性/重要性)重排; mem0 不可用时回退本地三级检索。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

# 必须在导入 mem0 之前生效(研究证实关闭后 posthog 线程仍可能创建, 网络层兜底见文档)
os.environ.setdefault("MEM0_TELEMETRY", "FALSE")

from sqlalchemy import select

from ..config import Config
from ..db import Memory
from ..llm import LLMGateway
from . import prompts, scoring
from .engine import MemoryEngine

log = logging.getLogger("echo.memory.mem0")

USER_ID = "owner"  # 单用户产品, 语义层固定命名空间


def _ollama_base_url(url: str) -> str:
    """cfg.embedding.base_url 是 OpenAI 兼容地址(.../v1); mem0 的 ollama embedder 要裸地址."""
    u = (url or "").rstrip("/")
    return u[:-2] if u.endswith("/v1") else u


def _write_embedding_marker(qdrant_dir: Path, model: str) -> None:
    """把 qdrant 集合建库时的 embedding 模型落盘成指纹: 重启换模型时能发现集合是旧的.

    local 引擎有 embedding_model 列逐条检测; mem0 的向量在 qdrant 里, 只能靠这个
    约定文件。旧集合不自动删(数据无价), 只给醒目警告让用户决定何时重建。
    """
    try:
        qdrant_dir.mkdir(parents=True, exist_ok=True)
        marker = qdrant_dir / ".embedding_model"
        prev = marker.read_text(encoding="utf-8").strip() if marker.exists() else ""
        if prev and model and prev != model:
            log.warning("embedding 模型已从 %s 换成 %s: qdrant 里的旧向量与新查询不可比, "
                        "语义检索会失真(目录层关键词检索不受影响)。建议停止服务后删除 %s "
                        "目录, 重启后 mem0 按新模型重建集合。",
                        prev, model, qdrant_dir)
        marker.write_text(model or "", encoding="utf-8")
    except OSError as e:
        log.debug("embedding 模型指纹写入失败(不影响运行): %s", e)


class Mem0Backend:
    def __init__(self, cfg: Config, gateway: LLMGateway, sessionmaker, mem0):
        self.cfg = cfg
        self.gw = gateway
        self.sm = sessionmaker
        # 目录账本按设计不存向量(语义层全在 qdrant): 关闭 local 引擎的缺失回填(T58),
        # 否则 mem0 模式每条记忆要打两次 embedding
        self.local = MemoryEngine(cfg, gateway, sessionmaker, backfill_missing=False)
        self.mem0 = mem0
        self._built_emb_model = cfg.embedding.model or ""  # 构建时的模型: 运行中被改掉时告警

    @classmethod
    def build(cls, cfg: Config, gateway: LLMGateway, sessionmaker) -> Mem0Backend:
        """构建 AsyncMemory 并组装后端(同步, 无网络调用)."""
        from mem0 import AsyncMemory

        from .provider import EchoLLM

        data_dir = Path(cfg.storage.data_dir).resolve()
        # LlmConfig 的 pydantic 校验器只认内置 provider 名(白名单硬编码),
        # 因此以 "openai" 名义通过构建, 紧接着整体替换为 EchoLLM(thinking 分级/无 max_tokens)
        mem0_cfg = {
            "vector_store": {
                "provider": "qdrant",
                "config": {
                    "collection_name": "echo_memories",
                    "embedding_model_dims": cfg.embedding.dim,
                    "path": str(data_dir / "qdrant"),  # local/embedded 模式, 落盘
                    "on_disk": True,
                },
            },
            "history_db_path": str(data_dir / "mem0_history.db"),
            "llm": {
                "provider": "openai",
                "config": {
                    "model": cfg.llm.model,
                    "api_key": cfg.llm.api_key or "empty",
                    "openai_base_url": cfg.llm.base_url,
                    "temperature": 0.2,
                    "max_tokens": 8000,  # 占位: EchoLLM 替换后不生效
                },
            },
            "embedder": {
                "provider": "ollama",
                "config": {
                    "model": cfg.embedding.model,
                    "embedding_dims": cfg.embedding.dim,
                    "ollama_base_url": _ollama_base_url(cfg.embedding.base_url),
                },
            },
            "custom_instructions": prompts.MEM0_CUSTOM_INSTRUCTIONS,
            "version": "v1.1",
        }
        mem0 = AsyncMemory.from_config(mem0_cfg)
        mem0.llm = EchoLLM({
            "model": cfg.llm.model,
            "base_url": cfg.llm.base_url,
            "api_key": cfg.llm.api_key or "empty",
            "temperature": 0.2,
            "thinking": cfg.llm.utility_thinking or None,
        })
        log.info("mem0 后端已构建: qdrant=%s, embedder=%s",
                 data_dir / "qdrant", cfg.embedding.model)
        _write_embedding_marker(data_dir / "qdrant", cfg.embedding.model or "")
        return cls(cfg, gateway, sessionmaker, mem0)

    # ---- 内部: 事件→目录同步 ------------------------------------------
    async def _apply_events(self, results: list[dict]) -> None:
        for ev in results or []:
            try:
                action = str(ev.get("event", "")).upper()
                mem0_id = str(ev.get("id", ""))
                content = str(ev.get("memory", "")).strip()
                if action == "ADD" and content:
                    meta = ev.get("metadata") or {}
                    await self.local.add(
                        content, kind=str(meta.get("kind") or "fact"),
                        importance=int(meta.get("importance") or 5),
                        source_message_id=meta.get("source_message_id"),
                        mem0_id=mem0_id)
                elif action in ("UPDATE", "SIGNED") and content and mem0_id:
                    row = await self.local.by_mem0_id(mem0_id)
                    if row:
                        await self.local.update_content(row.id, content)
                elif action == "DELETE" and mem0_id:
                    row = await self.local.by_mem0_id(mem0_id)
                    if row:
                        await self.local.deactivate(row.id)
            except Exception as e:  # noqa: BLE001  单条失败不拖垮整批
                log.warning("mem0 事件同步失败 %s: %s", ev.get("event"), e)

    # ---- MemoryBackend 协议: 写入 --------------------------------------
    async def add(self, content: str, kind: str = "fact",
                  source_message_id: str | None = None,
                  embedding=None, importance: int = 5) -> str:
        """显式写入(不经 LLM 改写): mem0 infer=False 存原文, 目录同步."""
        res = await self.mem0.add(
            [{"role": "user", "content": content}], user_id=USER_ID,
            metadata={"kind": kind, "importance": importance,
                      "source_message_id": source_message_id}, infer=False)
        events = (res or {}).get("results", [])
        await self._apply_events(events)
        row = await self.local.by_mem0_id(events[0]["id"]) if events else None
        return row.id if row else ""

    async def update_content(self, mid: str, content: str, embedding=None,
                             set_status: str | None = None) -> None:
        row = await self.local.by_id(mid)
        await self.local.update_content(mid, content, set_status=set_status)
        if row and row.mem0_id:
            try:
                await self.mem0.update(row.mem0_id, text=content)
            except Exception as e:  # noqa: BLE001
                log.warning("mem0.update 失败(目录已更新): %s", e)

    async def deactivate(self, mid: str) -> None:
        row = await self.local.by_id(mid)
        await self.local.deactivate(mid)
        if row and row.mem0_id:
            try:
                await self.mem0.delete(row.mem0_id)
            except Exception as e:  # noqa: BLE001
                log.warning("mem0.delete 失败(目录已停用): %s", e)

    async def supersede(self, mid: str, content: str, kind: str | None = None,
                        importance: int | None = None, embedding=None,
                        confidence: float = 0.9,
                        source_message_id: str | None = None) -> str | None:
        """取代(ADR-010): 目录层走本地引擎, 语义层旧条目删除+新条目补记."""
        old = await self.local.by_id(mid)
        new_id = await self.local.supersede(mid, content, kind=kind,
                                            importance=importance, confidence=confidence,
                                            source_message_id=source_message_id)
        if not new_id:
            return None
        if old and old.mem0_id:
            try:
                await self.mem0.delete(old.mem0_id)
            except Exception as e:  # noqa: BLE001
                log.warning("mem0.delete 失败(目录已取代): %s", e)
        try:  # 新条目走 infer=False 直存, mem0_id 手工挂回目录行(不经 _apply_events 防重复建行)
            row = await self.local.by_id(new_id)
            res = await self.mem0.add(
                [{"role": "user", "content": content}], user_id=USER_ID,
                metadata={"kind": row.kind, "importance": row.importance,
                          "source_message_id": row.source_message_id}, infer=False)
            events = (res or {}).get("results", [])
            if events and row:
                async with self.sm() as s, s.begin():
                    r = await s.get(Memory, new_id)
                    if r:
                        r.mem0_id = str(events[0]["id"])
        except Exception as e:  # noqa: BLE001
            log.warning("mem0 supersede 语义层同步失败(目录已更新): %s", e)
        return new_id

    async def confirm(self, mid: str) -> None:
        await self.local.confirm(mid)

    async def unsure(self, mid: str) -> None:
        await self.local.unsure(mid)

    async def shelve(self, mid: str) -> dict:
        """放下意图(T34): 只动目录账本(status/importance 是本地审计字段)."""
        return await self.local.shelve(mid)

    async def revive(self, mid: str) -> dict:
        return await self.local.revive(mid)

    async def shelved_intentions(self, limit: int = 20) -> list:
        return await self.local.shelved_intentions(limit=limit)

    async def update_meta(self, mid: str, kind: str | None = None,
                          importance: int | None = None,
                          status: str | None = None) -> None:
        await self.local.update_meta(mid, kind=kind, importance=importance, status=status)

    async def mark_recalled(self, ids: list[str]) -> None:
        await self.local.mark_recalled(ids)

    async def chain(self, mid: str) -> list:
        return await self.local.chain(mid)

    async def by_id(self, mid: str):
        """目录行直取(审计路由逐条校验存在性用)."""
        return await self.local.by_id(mid)

    async def by_ref(self, ref: str) -> Memory | None:
        """完整 id 或 8 位短前缀解析(对话内引用徽章用)."""
        return await self.local.by_ref(ref)

    # ---- 向量指纹维护: mem0 的向量在 qdrant 侧, 目录层不存向量 ----
    async def embedding_mismatch(self) -> int:
        # 目录层行没有 embedding(语义层全在 qdrant), 缺失回填已关(T58), 本地巡检恒为 0;
        # 换 embedding 模型后 qdrant 里的旧向量需清空 data/qdrant 重建(mem0 自身的合并
        # 管线会在写入时逐步修正), 这里不做目录级迁移以免误伤
        return await self.local.embedding_mismatch()

    def start_embedding_maintenance(self) -> None:
        cur = self.cfg.embedding.model or ""
        if cur and self._built_emb_model and cur != self._built_emb_model:
            # 设置页运行中换模型(本进程不会重建后端): 语义层立刻失真, 必须喊出来
            log.warning("运行中 embedding 模型已从 %s 换成 %s: qdrant 里的旧向量不可比, "
                        "语义检索会失真 —— 建议尽快重启并清空 data/qdrant 重建; "
                        "目录层关键词检索不受影响", self._built_emb_model, cur)
        self.local.start_embedding_maintenance()

    # ---- MemoryBackend 协议: 检索 --------------------------------------
    async def search(self, query: str, k: int = 6, include_expired: bool = False) -> list:
        """mem0 向量召回 + 目录三因子重排; 空结果/异常回退本地三级检索.

        include_expired: 问"我以前"时放开有效期——qdrant 侧只存现行条目, 故走本地目录。
        """
        if include_expired:
            return await self.local.search(query, k=k, include_expired=True)
        try:
            res = await self.mem0.search(
                query, filters={"user_id": USER_ID}, top_k=max(k * 3, 12))
            results = (res or {}).get("results", [])
        except Exception as e:  # noqa: BLE001
            log.warning("mem0 检索失败, 回退本地检索: %s", e)
            results = []
        if not results:
            return await self.local.search(query, k=k)

        # 关联目录行(一次批量查询)
        mem0_ids = [str(r.get("id")) for r in results]
        async with self.sm() as s:
            rows = (await s.execute(
                select(Memory).where(Memory.mem0_id.in_(mem0_ids))
            )).scalars().all()
        by_mem0 = {r.mem0_id: r for r in rows}

        scored = []
        for r in results:
            rel = float(r.get("score") or 0.0)
            row = by_mem0.get(str(r.get("id")))
            score = scoring.combined(rel, row) if row is not None else rel
            item = row if row is not None else _Shadow(
                id=str(r.get("id")), content=str(r.get("memory", "")))
            scored.append((item, score))
        scored.sort(key=lambda x: -x[1])
        return scored[:k]

    async def similar(self, content: str, k: int = 3) -> list:
        res = await self.search(content, k=k)
        return [m for m, _ in res]

    async def profiles(self) -> list:
        return await self.local.profiles()

    async def recent(self, limit: int = 50, q: str | None = None,
                     kind: str | None = None,
                     include_expired: bool = False,
                     status: str | None = None) -> list:
        return await self.local.recent(limit=limit, q=q, kind=kind,
                                       include_expired=include_expired, status=status)

    # Today/触发器依赖的目录级查询: mem0 只管语义层, 这些都委托本地账本
    async def stale(self, k_days: int, limit: int = 3, kind: str | None = None) -> list:
        return await self.local.stale(k_days, limit=limit, kind=kind)

    async def top_intentions(self, limit: int = 2, min_mentions: int = 2) -> list:
        return await self.local.top_intentions(limit=limit, min_mentions=min_mentions)

    async def trends(self, days: int = 30, limit: int = 6) -> list:
        return await self.local.trends(days=days, limit=limit)

    # ---- MemoryBackend 协议: 智能体自编辑 -------------------------------
    async def agent_remember(self, content: str, kind: str, importance: int) -> dict:
        try:
            mid = await self.add(content, kind, importance=importance)
            if not mid:  # mem0 未返回可映射事件, 退回纯目录写入
                mid = await self.local.add(content, kind, importance=importance)
        except Exception as e:  # noqa: BLE001  语义层故障时保底: 目录仍记账
            log.warning("mem0 写入失败, 退回本地目录: %s", e)
            mid = await self.local.add(content, kind, importance=importance)
        return {"ok": True, "id": mid, "content": content}

    async def agent_recall(self, query: str, limit: int = 5,
                           include_history: bool = False) -> dict:
        if include_history:
            # 历史检索走本地目录(向量在 qdrant 侧只存现行条目), FTS/LIKE 兜底
            hits = await self.local.search(query, k=min(max(limit, 1), 10),
                                           include_expired=True)
        else:
            hits = await self.search(query, k=min(max(limit, 1), 10))
        items = []
        for m, _ in hits:
            item = {"id": m.id[:8], "kind": getattr(m, "kind", "fact"),
                    "content": m.content, "importance": getattr(m, "importance", 5),
                    "status": getattr(m, "status", "unconfirmed") or "unconfirmed",
                    "valid_from": (m.valid_from.isoformat()
                                   if getattr(m, "valid_from", None) else None),
                    "valid_until": (m.valid_until.isoformat()
                                    if getattr(m, "valid_until", None) else None),
                    "confidence": round(getattr(m, "confidence", None) or 0.8, 2),
                    "history": []}
            if include_history and hasattr(m, "supersedes_id"):
                chain = await self.local.chain(m.id)
                item["history"] = [
                    {"content": h.content,
                     "valid_from": h.valid_from.isoformat() if h.valid_from else None,
                     "valid_until": h.valid_until.isoformat() if h.valid_until else None}
                    for h in chain if h.id != m.id]
            items.append(item)
        await self.local.mark_recalled([m.id for m, _ in hits
                                        if not isinstance(m, _Shadow)])
        return {"ok": True, "memories": items}

    async def agent_trends(self, days: int = 30, limit: int = 6) -> dict:
        return await self.local.agent_trends(days=days, limit=limit)

    async def agent_forget(self, query: str) -> dict:
        hits = await self.search(query, k=1)
        if not hits:
            return {"ok": False, "error": "没有找到匹配的记忆"}
        m = hits[0][0]
        if isinstance(m, _Shadow):
            # 目录缺行的迁移前老记忆: deactivate 只动目录等于没删, 直接删语义层
            try:
                await self.mem0.delete(m.id)
            except Exception as e:  # noqa: BLE001
                log.warning("mem0.delete 影子记忆失败: %s", e)
                return {"ok": False, "error": "删除失败, 请稍后再试"}
            return {"ok": True, "forgot": m.content}
        await self.deactivate(m.id)
        return {"ok": True, "forgot": m.content}

    # ---- MemoryBackend 协议: 抽取/反思管线 ------------------------------
    async def extract_from_conversation(self, recent: list) -> None:
        """语义抽取全权交给 mem0(内部走 EchoLLM + 中文 custom_instructions)."""
        msgs = [{"role": m["role"], "content": m["content"]}
                for m in recent if m.get("role") in ("user", "assistant")
                and m.get("content")]
        if not msgs:
            return
        try:
            res = await self.mem0.add(msgs, user_id=USER_ID)
            await self._apply_events((res or {}).get("results", []))
        except Exception as e:  # noqa: BLE001
            log.warning("mem0 记忆抽取失败(不影响对话): %s", e)

    async def reflect(self) -> dict:
        """整理记忆库: LLM 产出 merge/stale/insight 操作, 经本后端双边生效.

        候选集与本地引擎同规: 轮转复审(最新一半+最久未复审一半), 防老记忆永不被整理。
        矛盾扫描不适用: 目录层无向量, 语义层去重由 mem0 自身的合并管线负责。
        """
        rows = await self.local.review_set(limit=25)
        stats = {"added": 0, "merged": 0, "deactivated": 0, "conflicts": 0, "insights": []}
        if not rows:
            return stats
        listing = "\n".join(f"- id={m.id}: [{m.kind}] {m.content}" for m in rows)
        # LLM 返回的 id 只允许指向本次 listing 内的记忆(防网页注入指挥改写任意条)
        listed_ids = {m.id for m in rows}
        try:
            raw = await self.gw.complete(
                [{"role": "system", "content": prompts.REFLECT_SYSTEM},
                 {"role": "user", "content": f"记忆库:\n{listing}"}],
                temperature=0.2)
            ops = _parse_json_array(raw)
        except Exception as e:  # noqa: BLE001
            log.warning("记忆反思失败: %s", e)
            return stats
        for op in ops[:10]:
            try:
                if op.get("op") == "merge" and op.get("keep_id"):
                    newc = str(op.get("content") or "").strip()
                    if not newc:  # 与本地引擎同规: 缺 content 整单跳过, 防止抹空记忆
                        log.warning("反思 merge 缺 content, 跳过: keep=%s",
                                    op.get("keep_id"))
                        continue
                    if op["keep_id"] not in listed_ids:
                        log.warning("反思 merge 的 keep 不在候选集内, 跳过: %s",
                                    op.get("keep_id"))
                        continue
                    await self.update_content(op["keep_id"], newc)
                    for did in op.get("drop_ids", [])[:5]:
                        if str(did) in listed_ids:
                            await self.deactivate(str(did))
                    stats["merged"] += 1
                elif op.get("op") == "stale":
                    for did in op.get("drop_ids", [])[:5]:
                        if str(did) in listed_ids:
                            await self.deactivate(str(did))
                            stats["deactivated"] += 1
                elif op.get("op") == "insight" and op.get("content"):
                    await self.add(str(op["content"]), "profile", importance=8)
                    stats["added"] += 1
                    stats["insights"].append(str(op["content"]))
            except Exception as e:  # noqa: BLE001
                log.warning("反思操作失败 %s: %s", op.get("op"), e)
        await self.local.mark_reviewed(listed_ids)
        return stats


class _Shadow:
    """mem0 命中但目录缺失的影子结果(迁移前的老记忆), 只承载检索展示字段."""

    def __init__(self, id: str, content: str):  # noqa: A002
        self.id = id
        self.content = content
        self.kind = "fact"
        self.importance = 5


def _parse_json_array(raw: str) -> list:
    import json
    import re
    raw = (raw or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw)
    m = re.search(r"\[.*\]", raw, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
        return [d for d in data if isinstance(d, dict)]
    except json.JSONDecodeError:
        return []
