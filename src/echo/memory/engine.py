"""记忆引擎(本地实现): 写入/三因子检索/智能体自编辑/抽取合并/反思.

这是 MemoryBackend 协议的内置实现(P2 增加 mem0 后端, 经工厂切换)。
智能体自编辑记忆(remember/recall/forget)参考 MemGPT/Letta,
两阶段抽取合并参考 mem0, 睡眠时反思参考 Letta sleep-time compute。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re

import numpy as np
from sqlalchemy import select, text, update

from ..config import Config
from ..db import Memory
from ..llm import LLMGateway
from . import prompts, scoring
from .text import fts_query, ngrams

log = logging.getLogger("echo.memory")

_FTS_SEARCH = text(
    "SELECT m.id FROM memories m JOIN memories_fts f ON f.rowid = m.rowid "
    "WHERE memories_fts MATCH :q AND m.active = 1 ORDER BY rank LIMIT :k"
)


class MemoryEngine:
    def __init__(self, cfg: Config, gateway: LLMGateway, sessionmaker):
        self.cfg = cfg
        self.gw = gateway
        self.sm = sessionmaker
        self._version = 0            # 写入后 +1, 使向量缓存失效
        self._cache: list = []

    # ---- 写入 -------------------------------------------------------
    def bump(self) -> None:
        self._version += 1
        self._cache = []

    async def add(self, content: str, kind: str = "fact",
                  source_message_id: str | None = None,
                  embedding=None,
                  importance: int = 5,
                  mem0_id: str | None = None) -> str:
        m = Memory(content=content, kind=kind, source_message_id=source_message_id,
                   importance=max(1, min(10, int(importance))), mem0_id=mem0_id)
        if embedding is not None:
            m.embedding = embedding.tobytes()
        async with self.sm() as s, s.begin():
            s.add(m)
            await s.flush()
            rowid = (await s.execute(
                text("SELECT rowid FROM memories WHERE id = :id"), {"id": m.id})).scalar()
            await s.execute(
                text("INSERT INTO memories_fts(rowid, content) VALUES (:r, :c)"),
                {"r": rowid, "c": ngrams(content)})
        self.bump()
        return m.id

    async def by_mem0_id(self, mem0_id: str) -> Memory | None:
        """按 mem0 语义层 id 反查目录行(仅 mem0 后端使用)."""
        async with self.sm() as s:
            return (await s.execute(
                select(Memory).where(Memory.mem0_id == mem0_id)
                .order_by(Memory.updated_at.desc()))).scalars().first()

    async def by_id(self, mid: str) -> Memory | None:
        async with self.sm() as s:
            return await s.get(Memory, mid)

    async def update_content(self, mid: str, content: str,
                             embedding=None) -> None:
        async with self.sm() as s, s.begin():
            m = await s.get(Memory, mid)
            if not m:
                return
            m.content = content
            if embedding is not None:
                m.embedding = embedding.tobytes()
            await s.execute(
                text("UPDATE memories_fts SET content = :c "
                     "WHERE rowid = (SELECT rowid FROM memories WHERE id = :id)"),
                {"c": ngrams(content), "id": mid})
        self.bump()

    async def deactivate(self, mid: str) -> None:
        async with self.sm() as s, s.begin():
            await s.execute(update(Memory).where(Memory.id == mid).values(active=False))
        self.bump()

    async def bump_mention(self, mid: str) -> None:
        """意图被再次提及: mention_count+1(意图复活与"最近一直在想"的数据源)."""
        async with self.sm() as s, s.begin():
            m = await s.get(Memory, mid)
            if m:
                m.mention_count = (m.mention_count or 1) + 1
        self.bump()

    # ---- 检索(三因子打分) ---------------------------------------------
    async def _vectors(self) -> list:
        if self._cache:
            return self._cache
        async with self.sm() as s:
            rows = (await s.execute(
                select(Memory.id, Memory.embedding)
                .where(Memory.active, Memory.embedding.is_not(None))
            )).all()
        self._cache = [(r.id, np.frombuffer(r.embedding, dtype=np.float32)) for r in rows]
        return self._cache

    async def search(self, query: str, k: int = 6, qv=None) -> list:
        """向量优先(三因子合成), 未配置/失败回退 FTS(时近+重要), 再回退 LIKE.

        qv: 调用方已算好的查询向量 —— 合并管线里同文本只 embed 一次(T13).
        """
        async with self.sm() as s:
            if qv is None and self.cfg.embedding_ready:
                qv = await self.gw.embed_one(query)
            if qv is not None:
                vecs = await self._vectors()
                scored = []
                for mid, v in vecs:
                    if len(v) != len(qv):
                        continue
                    rel = float(np.dot(v, qv))
                    if rel > 0.3:
                        scored.append((mid, rel))
                scored.sort(key=lambda x: -x[1])
                ids = [mid for mid, _ in scored[: k * 2]]
                if ids:
                    rows = (await s.execute(
                        select(Memory).where(Memory.id.in_(ids), Memory.active)
                    )).scalars().all()
                    by_id = {m.id: m for m in rows}
                    out = [(by_id[mid], scoring.combined(rel, by_id[mid]))
                           for mid, rel in scored[: k * 2] if mid in by_id]
                    out.sort(key=lambda x: -x[1])
                    return out[:k]
            # FTS 回退: 无相关度信号, 用时近性+重要性
            fq = fts_query(query)
            if fq:
                try:
                    ids = (await s.execute(_FTS_SEARCH, {"q": fq, "k": k * 2})).scalars().all()
                except Exception as e:  # noqa: BLE001
                    log.warning("FTS 查询失败: %s", e)
                    ids = []
                if ids:
                    rows = (await s.execute(
                        select(Memory).where(Memory.id.in_(ids))
                    )).scalars().all()
                    out = [(m, 0.5 * scoring.recency(m.updated_at) + 0.5 * m.importance / 10.0)
                           for m in rows]
                    out.sort(key=lambda x: -x[1])
                    return out[:k]
            # LIKE 兜底: 单字中文("猫")无法命中 bigram 索引时的最后防线
            if query.strip():
                rows = (await s.execute(
                    select(Memory).where(
                        Memory.active, Memory.content.like(f"%{query[:64]}%"))
                    .order_by(Memory.updated_at.desc()).limit(k)
                )).scalars().all()
                return [(m, 0.0) for m in rows]
            return []

    async def similar(self, content: str, k: int = 3, qv=None) -> list:
        res = await self.search(content, k=k, qv=qv)
        return [m for m, _ in res]

    async def profiles(self) -> list:
        async with self.sm() as s:
            return list((await s.execute(
                select(Memory).where(Memory.active, Memory.kind == "profile")
                .order_by(Memory.updated_at.desc()).limit(30)
            )).scalars().all())

    async def recent(self, limit: int = 50, q: str | None = None,
                     kind: str | None = None) -> list:
        async with self.sm() as s:
            base = select(Memory).where(Memory.active)
            if q:
                base = base.where(Memory.content.like(f"%{q}%"))
            if kind:
                base = base.where(Memory.kind == kind)
            stmt = base.order_by(Memory.updated_at.desc()).limit(limit)
            return list((await s.execute(stmt)).scalars().all())

    async def stale(self, k_days: int, limit: int = 3,
                    kind: str | None = None) -> list:
        """久违话题: 超过 k 天未被更新的活跃记忆, 供简报自然回访(T5).

        默认排除 profile(画像常驻注入无"久违"意义); kind 指定时只取该类型
        (如 kind="intention" → "🕰 很久以前你想做").
        """
        cutoff = dt.datetime.now() - dt.timedelta(days=k_days)
        async with self.sm() as s:
            conds = [Memory.active, Memory.updated_at < cutoff]
            conds.append(Memory.kind == kind if kind else Memory.kind != "profile")
            return list((await s.execute(
                select(Memory).where(*conds)
                .order_by(Memory.importance.desc(), Memory.mention_count.desc(),
                          Memory.updated_at)
                .limit(limit))).scalars().all())

    async def top_intentions(self, limit: int = 2, min_mentions: int = 2) -> list:
        """高提及意图: "💭 你最近一直在想"的数据源(T27)."""
        async with self.sm() as s:
            return list((await s.execute(
                select(Memory).where(Memory.active, Memory.kind == "intention",
                                     Memory.mention_count >= min_mentions)
                .order_by(Memory.mention_count.desc(), Memory.updated_at.desc())
                .limit(limit))).scalars().all())

    # ---- 智能体自编辑工具(MemGPT式) --------------------------------------
    async def agent_remember(self, content: str, kind: str, importance: int) -> dict:
        emb = await self._emb(content)
        mid = await self.add(content, kind, importance=importance, embedding=emb)
        return {"ok": True, "id": mid, "content": content}

    async def agent_recall(self, query: str, limit: int = 5) -> dict:
        hits = await self.search(query, k=min(max(limit, 1), 10))
        return {"ok": True, "memories": [
            {"id": m.id[:8], "kind": m.kind, "content": m.content,
             "importance": m.importance} for m, _ in hits]}

    async def agent_forget(self, query: str) -> dict:
        hits = await self.search(query, k=1)
        if not hits:
            return {"ok": False, "error": "没有找到匹配的记忆"}
        m = hits[0][0]
        await self.deactivate(m.id)
        return {"ok": True, "forgot": m.content}

    # ---- 抽取管线(后台任务调用) --------------------------------------
    async def extract_from_conversation(self, recent: list) -> None:
        """recent: [{role, content}], 只取 user/assistant."""
        convo = "\n".join(
            f"{'用户' if m['role'] == 'user' else 'Echo'}: {m['content'][:400]}"
            for m in recent if m.get("role") in ("user", "assistant")
        )
        if not convo.strip():
            return
        try:
            raw = await self.gw.complete(
                [{"role": "system",
                  "content": prompts.EXTRACT_SYSTEM.format(max_items=self.cfg.memory.max_candidates)},
                 {"role": "user", "content": convo}],
                temperature=0.2)
            candidates = self._parse_json_array(raw)
            for c in candidates[: self.cfg.memory.max_candidates]:
                content = str(c.get("content", "")).strip()
                kind = c.get("kind") if c.get("kind") in ("fact", "profile", "episode", "intention") else "fact"
                try:
                    importance = int(c.get("importance", 5))
                except (TypeError, ValueError):
                    importance = 5
                if content:
                    await self._merge_one(content, kind, importance)
        except Exception as e:  # noqa: BLE001
            log.warning("记忆抽取失败(不影响对话): %s", e)

    async def _merge_one(self, content: str, kind: str, importance: int = 5) -> None:
        emb = await self._emb(content)  # 同文本只算一次, 检索/存储共用(T13)
        oldies = await self.similar(content, k=3, qv=emb)
        if not oldies:
            await self.add(content, kind, importance=importance, embedding=emb)
            return
        listing = "\n".join(f"- id={m.id}: {m.content}" for m in oldies)
        try:
            raw = await self.gw.complete(
                [{"role": "system", "content": prompts.MERGE_SYSTEM},
                 {"role": "user",
                  "content": f"新记忆: {content}\n相似旧记忆:\n{listing}"}],
                temperature=0.1)
            decision = self._parse_json_obj(raw)
        except Exception:  # noqa: BLE001
            decision = {"action": "add"}
        action = decision.get("action", "add")
        if action == "add":
            await self.add(content, kind, importance=importance, embedding=emb)
        elif action == "update" and decision.get("target_id"):
            newc = str(decision.get("content") or content)
            await self.update_content(decision["target_id"], newc, embedding=await self._emb(newc))
            # 再次提及同一意图 → mention_count+1(T27 意图复活的数据源); target 须在候选集内(T13)
            target = next((m for m in oldies if m.id == decision.get("target_id")), None)
            if target is not None and target.kind == "intention":
                await self.bump_mention(target.id)
        elif action == "delete" and decision.get("target_id"):
            await self.deactivate(decision["target_id"])

    # ---- 睡眠时反思(触发器调用, 参考 Letta sleep-time compute) -----------
    async def reflect(self) -> dict:
        """整理记忆库: 合并重复/清除过时/生成洞察. 返回统计."""
        async with self.sm() as s:
            rows = (await s.execute(
                select(Memory).where(Memory.active)
                .order_by(Memory.updated_at.desc()).limit(50)
            )).scalars().all()
        stats = {"added": 0, "merged": 0, "deactivated": 0, "insights": []}
        if not rows:
            return stats
        listing = "\n".join(f"- id={m.id}: [{m.kind}] {m.content}" for m in rows)
        try:
            raw = await self.gw.complete(
                [{"role": "system", "content": prompts.REFLECT_SYSTEM},
                 {"role": "user", "content": f"记忆库:\n{listing}"}],
                temperature=0.2)
            ops = self._parse_json_array(raw)
        except Exception as e:  # noqa: BLE001
            log.warning("记忆反思失败: %s", e)
            return stats
        for op in ops[:10]:
            try:
                if op.get("op") == "merge" and op.get("keep_id"):
                    await self.update_content(op["keep_id"], str(op.get("content", "")),
                                              embedding=await self._emb(str(op.get("content", ""))))
                    for did in op.get("drop_ids", [])[:5]:
                        await self.deactivate(str(did))
                    stats["merged"] += 1
                elif op.get("op") == "stale":
                    for did in op.get("drop_ids", [])[:5]:
                        await self.deactivate(str(did))
                    stats["deactivated"] += len(op.get("drop_ids", [])[:5])
                elif op.get("op") == "insight" and op.get("content"):
                    await self.add(str(op["content"]), "profile", importance=8,
                                   embedding=await self._emb(str(op["content"])))
                    stats["added"] += 1
                    stats["insights"].append(str(op["content"]))
            except Exception as e:  # noqa: BLE001
                log.warning("反思操作失败 %s: %s", op.get("op"), e)
        return stats

    async def _emb(self, content: str):
        if not self.cfg.embedding_ready:
            return None
        return await self.gw.embed_one(content)

    # ---- json 解析 ----------------------------------------------------
    @staticmethod
    def _strip_fence(raw: str) -> str:
        raw = raw.strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```[a-zA-Z]*\n?", "", raw)
            raw = re.sub(r"\n?```$", "", raw)
        return raw.strip()

    def _parse_json_array(self, raw: str) -> list:
        raw = self._strip_fence(raw)
        m = re.search(r"\[.*\]", raw, re.S)
        if not m:
            return []
        try:
            data = json.loads(m.group(0))
            return [d for d in data if isinstance(d, dict)]
        except json.JSONDecodeError:
            return []

    def _parse_json_obj(self, raw: str) -> dict:
        raw = self._strip_fence(raw)
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            return {}
        try:
            data = json.loads(m.group(0))
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}
