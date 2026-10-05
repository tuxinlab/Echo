"""记忆引擎(本地实现): 写入/三因子检索/智能体自编辑/抽取合并/反思.

这是 MemoryBackend 协议的内置实现(P2 增加 mem0 后端, 经工厂切换)。
智能体自编辑记忆(remember/recall/forget)参考 MemGPT/Letta,
两阶段抽取合并参考 mem0, 睡眠时反思参考 Letta sleep-time compute。

双时态(ADR-010): 记忆永不物理覆盖——新信息取代旧信息时, 旧行关上
valid_until 留档, 新行带 valid_from 与 supersedes_id 开启新纪元;
常规召回只取现行有效(valid_until IS NULL), 明确问历史时放开。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re

import numpy as np
from sqlalchemy import select, text, update

from ..config import Config
from ..db import Memory, now
from ..llm import LLMGateway
from . import prompts, scoring
from .text import fts_query, ngrams

log = logging.getLogger("echo.memory")

_FTS_SEARCH = text(
    "SELECT m.id FROM memories m JOIN memories_fts f ON f.rowid = m.rowid "
    "WHERE memories_fts MATCH :q AND m.active = 1 AND m.valid_until IS NULL "
    "ORDER BY rank LIMIT :k"
)

SHELVE_AUTO_THRESHOLD = 2  # 连续放下 N 次 → 自动 shelved(T34 意图生命周期)


class MemoryEngine:
    def __init__(self, cfg: Config, gateway: LLMGateway, sessionmaker):
        self.cfg = cfg
        self.gw = gateway
        self.sm = sessionmaker
        self._cache: list = []

    # ---- 写入 -------------------------------------------------------
    def bump(self) -> None:
        """整表失效缓存(逃生舱): 现在只在无关向量的批量维护后调用。
        增删改走 _cache_add/_cache_drop 增量维护 —— 抽取管线一轮要写 N 条候选,
        以前每次写都清空, 下一个候选的相似度检索就得全表重读一遍 embedding。"""
        self._cache = []

    def _cache_add(self, mid: str, embedding) -> None:
        if embedding is None:
            return
        vec = np.asarray(embedding, dtype=np.float32)
        self._cache.append((mid, vec))

    def _cache_drop(self, mid: str) -> None:
        self._cache = [x for x in self._cache if x[0] != mid]

    def _cache_replace(self, mid: str, embedding) -> None:
        # 只替换已在缓存里的条目: update_content 也可能被用于非 active 记忆,
        # 那种情况不该因为换了向量就进缓存; 不在缓存里的等下次整表重载自然跟上
        vec = np.asarray(embedding, dtype=np.float32)
        self._cache = [(mid, vec) if x[0] == mid else x for x in self._cache]

    async def add(self, content: str, kind: str = "fact",
                  source_message_id: str | None = None,
                  embedding=None,
                  importance: int = 5,
                  mem0_id: str | None = None,
                  confidence: float = 0.8,
                  occurred_at: dt.datetime | None = None,
                  supersedes_id: str | None = None,
                  created_by: str = "extract") -> str:
        m = Memory(content=content, kind=kind, source_message_id=source_message_id,
                   importance=max(1, min(10, int(importance))), mem0_id=mem0_id,
                   confidence=max(0.0, min(1.0, float(confidence))),
                   occurred_at=occurred_at, supersedes_id=supersedes_id,
                   created_by=created_by, valid_from=now())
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
        self._cache_add(m.id, embedding)
        return m.id

    async def supersede(self, mid: str, content: str, kind: str | None = None,
                        importance: int | None = None, embedding=None,
                        confidence: float = 0.9,
                        source_message_id: str | None = None) -> str | None:
        """新记忆取代旧记忆(ADR-010): 旧行关 valid_until 留档, 新行开启 valid_from.

        返回新记忆 id; 旧记忆不存在或已停用时返回 None(调用方自行 add)。
        """
        async with self.sm() as s, s.begin():
            old = await s.get(Memory, mid)
            if not old or not old.active:
                return None
            old.valid_until = now()
            old.status = "corrected"  # 被新事实取代, 留档可追溯(T30)
            new = Memory(content=content, kind=kind or old.kind,
                         importance=max(1, min(10, int(importance or old.importance))),
                         confidence=max(0.0, min(1.0, float(confidence))),
                         supersedes_id=old.id, valid_from=now(),
                         created_by="extract",
                         source_message_id=source_message_id or old.source_message_id)
            if embedding is not None:
                new.embedding = embedding.tobytes()
            s.add(new)
            await s.flush()
            rowid = (await s.execute(
                text("SELECT rowid FROM memories WHERE id = :id"), {"id": new.id})).scalar()
            await s.execute(
                text("INSERT INTO memories_fts(rowid, content) VALUES (:r, :c)"),
                {"r": rowid, "c": ngrams(content)})
        self._cache_drop(old.id)
        self._cache_add(new.id, embedding)
        return new.id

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
                             embedding=None, set_status: str | None = None) -> None:
        async with self.sm() as s, s.begin():
            m = await s.get(Memory, mid)
            if not m:
                return
            m.content = content
            if set_status:
                m.status = set_status
            if embedding is not None:
                m.embedding = embedding.tobytes()
            await s.execute(
                text("UPDATE memories_fts SET content = :c "
                     "WHERE rowid = (SELECT rowid FROM memories WHERE id = :id)"),
                {"c": ngrams(content), "id": mid})
        if embedding is not None:
            self._cache_replace(mid, embedding)

    async def deactivate(self, mid: str) -> None:
        async with self.sm() as s, s.begin():
            await s.execute(update(Memory).where(Memory.id == mid)
                            .values(active=False, status="rejected"))
        self._cache_drop(mid)

    async def confirm(self, mid: str) -> None:
        """用户确认记忆属实: 刷 last_confirmed_at + 置信度微升(T30 面板 ✓)."""
        async with self.sm() as s, s.begin():
            m = await s.get(Memory, mid)
            if m:
                m.last_confirmed_at = now()
                m.status = "confirmed"
                m.confidence = min(1.0, (m.confidence or 0.8) + 0.1)

    async def update_meta(self, mid: str, kind: str | None = None,
                          importance: int | None = None,
                          status: str | None = None) -> None:
        """人工修正元数据(PATCH 路由); 只接受合法 status."""
        if status is not None and status not in (
                "unconfirmed", "confirmed", "corrected", "rejected", "unsure", "shelved"):
            return
        async with self.sm() as s, s.begin():
            m = await s.get(Memory, mid)
            if not m:
                return
            if kind:
                m.kind = kind
            if importance is not None:
                m.importance = max(1, min(10, int(importance)))
            if status:
                m.status = status

    async def unsure(self, mid: str) -> None:
        """用户存疑: 降权保留(T30 面板 ?)——重要性降档、状态标记, 不删除.

        重复存疑不再重复降档(连点 ? 不会把重要性磨到 1), 只在首次进入 unsure 时降.
        """
        async with self.sm() as s, s.begin():
            m = await s.get(Memory, mid)
            if m:
                if (m.status or "unconfirmed") != "unsure":
                    m.importance = max(1, m.importance - 2)
                m.status = "unsure"

    async def shelve(self, mid: str) -> dict:
        """放下一个意图(T34): importance 降一档; 连续放下 ≥2 次自动 shelved——
        退出简报点名/Today/复活消息, 但保留在记忆库(审计页"已放下"组可查可复活).

        第一次放下是"降档警告"(材料§九: 该问的是还想不想做, 而不是继续催);
        第二次是"用户已经用行动回答了"。
        """
        async with self.sm() as s, s.begin():
            m = await s.get(Memory, mid)
            if not m:
                return {"ok": False}
            m.importance = max(1, m.importance - 1)
            m.shelve_count = (m.shelve_count or 0) + 1
            if m.shelve_count >= SHELVE_AUTO_THRESHOLD:
                m.status = "shelved"
            return {"ok": True, "shelved": m.status == "shelved",
                    "shelve_count": m.shelve_count}

    async def revive(self, mid: str) -> dict:
        """仍想做(T34): 复活一个(可能已搁置的)意图——算一次用户确认+提及,
        恢复一档重要性, 清零放下计数, 重新进入简报点名与 Today."""
        async with self.sm() as s, s.begin():
            m = await s.get(Memory, mid)
            if not m:
                return {"ok": False}
            m.status = "confirmed"  # 用户亲口说还想做 = 一次确认
            m.last_confirmed_at = now()
            m.mention_count = (m.mention_count or 1) + 1
            m.shelve_count = 0
            m.importance = min(10, m.importance + 1)
            return {"ok": True, "content": m.content, "mention_count": m.mention_count}

    async def bump_mention(self, mid: str) -> None:
        """意图被再次提及: mention_count+1(意图复活与"最近一直在想"的数据源)."""
        async with self.sm() as s, s.begin():
            m = await s.get(Memory, mid)
            if m:
                m.mention_count = (m.mention_count or 1) + 1

    async def mark_recalled(self, ids: list[str]) -> None:
        """召回追踪: last_recalled_at/recall_count(记忆审计与"还在用它"信号)."""
        ids = [i for i in ids if i]
        if not ids:
            return
        async with self.sm() as s, s.begin():
            await s.execute(
                update(Memory).where(Memory.id.in_(ids))
                .values(last_recalled_at=now(),
                        recall_count=Memory.recall_count + 1))

    async def chain(self, mid: str) -> list[Memory]:
        """mid 所在的取代链(祖先+自身+后代), 按 valid_from 排序 —— 意图时间线的数据源."""
        async with self.sm() as s:
            node = await s.get(Memory, mid)
            if not node:
                return []
            ancestors: list[Memory] = []
            cur = node
            while cur.supersedes_id:
                cur = await s.get(Memory, cur.supersedes_id)
                if not cur or cur in ancestors:
                    break
                ancestors.append(cur)
            members = list(reversed(ancestors)) + [node]  # 祖先(旧)→自身
            seen = {m.id for m in members}
            cur = node
            while True:  # 后代(新)——链是线性的: 每个旧 id 只被一条新记录取代
                nxt = (await s.execute(
                    select(Memory).where(Memory.supersedes_id == cur.id)
                    .order_by(Memory.valid_from))).scalars().first()
                if not nxt or nxt.id in seen:
                    break
                members.append(nxt)
                seen.add(nxt.id)
                cur = nxt
            return members

    # ---- 检索(三因子打分) ---------------------------------------------
    async def _vectors(self) -> list:
        if self._cache:
            return self._cache
        async with self.sm() as s:
            # 只缓存现行有效(valid_until 只会被写成过去时刻, 故 IS NULL ≡ 当前有效)
            rows = (await s.execute(
                select(Memory.id, Memory.embedding)
                .where(Memory.active, Memory.valid_until.is_(None),
                       Memory.embedding.is_not(None))
            )).all()
        self._cache = [(r.id, np.frombuffer(r.embedding, dtype=np.float32)) for r in rows]
        return self._cache

    async def search(self, query: str, k: int = 6, qv=None,
                     include_expired: bool = False) -> list:
        """向量优先(三因子合成), 未配置/失败回退 FTS(时近+重要), 再回退 LIKE.

        qv: 调用方已算好的查询向量 —— 合并管线里同文本只 embed 一次(T13)。
        include_expired: 放开有效性过滤, 供"我以前是不是…"类历史问题(T30)。
        """
        # embed 先行: embedding 端点慢(重试最长 3×60s)时不能占着连接池槽位干等网络,
        # 否则并发召回会和聊天落库/Today/调度器抢连接
        if qv is None and self.cfg.embedding_ready:
            qv = await self.gw.embed_one(query)
        async with self.sm() as s:
            if qv is None:
                pass  # 未配置 embedding → 直接走 FTS/LIKE
            elif not include_expired:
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
            else:  # 历史检索: 全量向量(含已失效)暴力扫, 命中后不过滤有效期
                rows = (await s.execute(
                    select(Memory.id, Memory.embedding, Memory)
                    .where(Memory.active, Memory.embedding.is_not(None)))).all()
                scored = []
                for _mid, v, m in rows:
                    if len(v) != len(qv):
                        continue
                    rel = float(np.dot(v, qv))
                    if rel > 0.3:
                        scored.append((m, rel))
                scored.sort(key=lambda x: -x[1])
                return [(m, rel) for m, rel in scored[:k]]
            # FTS 回退: 无相关度信号, 用时近性+重要性
            fq = fts_query(query)
            if fq:
                try:
                    if include_expired:
                        ids = (await s.execute(
                            text("SELECT m.id FROM memories m JOIN memories_fts f "
                                 "ON f.rowid = m.rowid WHERE memories_fts MATCH :q "
                                 "AND m.active = 1 ORDER BY rank LIMIT :k"),
                            {"q": fq, "k": k * 2})).scalars().all()
                    else:
                        ids = (await s.execute(_FTS_SEARCH, {"q": fq, "k": k * 2})).scalars().all()
                except Exception as e:  # noqa: BLE001
                    log.warning("FTS 查询失败: %s", e)
                    ids = []
                if ids:
                    rows = (await s.execute(
                        select(Memory).where(Memory.id.in_(ids))
                    )).scalars().all()
                    # 历史检索(include_expired)不乘 trust: 问"以前"时存疑/已放下的
                    # 旧事照样该被找到, 排序只看主题命中+时近+重要(T33 修订)
                    out = [(m, (0.5 * scoring.recency(m.updated_at)
                                + 0.5 * m.importance / 10.0)
                            * (1.0 if include_expired else scoring.trust(m)))
                           for m in rows]
                    out.sort(key=lambda x: -x[1])
                    return out[:k]
            # LIKE 兜底: 单字中文("猫")无法命中 bigram 索引时的最后防线
            if query.strip():
                conds = [Memory.active, Memory.content.like(f"%{query[:64]}%")]
                if not include_expired:
                    conds.append(Memory.valid_until.is_(None))
                rows = (await s.execute(
                    select(Memory).where(*conds)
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
                select(Memory).where(Memory.active, Memory.valid_until.is_(None),
                                     Memory.kind == "profile")
                .order_by(Memory.updated_at.desc()).limit(30)
            )).scalars().all())

    async def recent(self, limit: int = 50, q: str | None = None,
                     kind: str | None = None,
                     include_expired: bool = False,
                     status: str | None = None) -> list:
        async with self.sm() as s:
            conds = [Memory.active]
            if not include_expired:
                conds.append(Memory.valid_until.is_(None))
            if q:
                conds.append(Memory.content.like(f"%{q}%"))
            if kind:
                conds.append(Memory.kind == kind)
            if status:
                conds.append(Memory.status == status)  # 如 status="shelved" → 审计页"已放下"组(T34)
            stmt = (select(Memory).where(*conds)
                    .order_by(Memory.updated_at.desc()).limit(limit))
            return list((await s.execute(stmt)).scalars().all())

    async def stale(self, k_days: int, limit: int = 3,
                    kind: str | None = None) -> list:
        """久违话题: 超过 k 天未被更新的活跃记忆, 供简报自然回访(T5).

        默认排除 profile(画像常驻注入无"久违"意义); kind 指定时只取该类型
        (如 kind="intention" → "🕰 很久以前你想做").
        """
        cutoff = dt.datetime.now() - dt.timedelta(days=k_days)
        async with self.sm() as s:
            conds = [Memory.active, Memory.valid_until.is_(None),
                     Memory.status != "shelved",  # 已放下的意图退出"很久没提"回访(T34)
                     Memory.updated_at < cutoff]
            conds.append(Memory.kind == kind if kind else Memory.kind != "profile")
            return list((await s.execute(
                select(Memory).where(*conds)
                .order_by(Memory.importance.desc(), Memory.mention_count.desc(),
                          Memory.updated_at)
                .limit(limit))).scalars().all())

    async def top_intentions(self, limit: int = 2, min_mentions: int = 2) -> list:
        """高提及意图: "💭 你最近一直在想"的数据源(T27). 已放下的不再点名(T34)."""
        async with self.sm() as s:
            return list((await s.execute(
                select(Memory).where(Memory.active, Memory.valid_until.is_(None),
                                     Memory.status != "shelved",
                                     Memory.kind == "intention",
                                     Memory.mention_count >= min_mentions)
                .order_by(Memory.mention_count.desc(), Memory.updated_at.desc())
                .limit(limit))).scalars().all())

    async def shelved_intentions(self, limit: int = 20) -> list:
        """已放下(搁置)的意图: 记忆审计页"已放下"组的数据源(T34).

        不主动回访, 但可查、可一键复活——材料§十的 SOMEDAY 栖息地。
        """
        async with self.sm() as s:
            return list((await s.execute(
                select(Memory).where(Memory.active, Memory.valid_until.is_(None),
                                     Memory.status == "shelved",
                                     Memory.kind == "intention")
                .order_by(Memory.updated_at.desc()).limit(limit))).scalars().all())

    async def trends(self, days: int = 30, limit: int = 6) -> list[Memory]:
        """近期关注趋势: "我最近都在想什么"的数据源(参考架构 42).

        取窗口内仍活跃的 fact/intention, 按提及次数+最近活跃排序;
        已放下(shelved)的意图不算"在想"——用户已用行动回答过了(T34)。
        """
        since = dt.datetime.now() - dt.timedelta(days=max(days, 1))
        async with self.sm() as s:
            return list((await s.execute(
                select(Memory).where(
                    Memory.active, Memory.valid_until.is_(None),
                    Memory.status != "shelved",
                    Memory.kind.in_(("fact", "intention")),
                    Memory.updated_at >= since)
                .order_by(Memory.mention_count.desc(), Memory.updated_at.desc())
                .limit(limit))).scalars().all())

    # ---- 智能体自编辑工具(MemGPT式) --------------------------------------
    async def agent_remember(self, content: str, kind: str, importance: int) -> dict:
        emb = await self._emb(content)
        mid = await self.add(content, kind, importance=importance, embedding=emb,
                             created_by="agent")
        return {"ok": True, "id": mid, "content": content}

    @staticmethod
    def _recall_item(m: Memory, with_history: list[Memory] | None = None) -> dict:
        item = {"id": m.id[:8], "kind": m.kind, "content": m.content,
                "importance": m.importance,
                "status": getattr(m, "status", "unconfirmed") or "unconfirmed",
                "valid_from": m.valid_from.isoformat() if m.valid_from else None,
                "valid_until": m.valid_until.isoformat() if m.valid_until else None,
                "confidence": round(m.confidence or 0.8, 2),
                "history": [
                    {"content": h.content,
                     "valid_from": h.valid_from.isoformat() if h.valid_from else None,
                     "valid_until": h.valid_until.isoformat() if h.valid_until else None}
                    for h in (with_history or [])]}
        return item

    async def agent_recall(self, query: str, limit: int = 5,
                           include_history: bool = False) -> dict:
        """召回; include_history 放开有效期并附取代链, 答"我以前是不是…"类问题."""
        hits = await self.search(query, k=min(max(limit, 1), 10),
                                 include_expired=include_history)
        items = []
        for m, _ in hits:
            hist = None
            if include_history:
                chain = await self.chain(m.id)
                hist = [h for h in chain if h.id != m.id]
            items.append(self._recall_item(m, hist))
        await self.mark_recalled([m.id for m, _ in hits])
        return {"ok": True, "memories": items}

    async def agent_trends(self, days: int = 30, limit: int = 6) -> dict:
        rows = await self.trends(days=min(max(days, 1), 365), limit=min(max(limit, 1), 10))
        return {"ok": True, "days": days, "topics": [
            {"kind": m.kind, "content": m.content,
             "mention_count": m.mention_count or 1,
             "importance": m.importance,
             "first_seen": m.created_at.isoformat() if m.created_at else None,
             "last_active": m.updated_at.isoformat() if m.updated_at else None}
            for m in rows]}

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
        # 来源消息: 取本轮最后一条带 id 的用户消息(记忆回链对话用, T30)
        source_mid = next((m.get("id") for m in reversed(recent)
                           if m.get("role") == "user" and m.get("id")), None)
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
                    await self._merge_one(content, kind, importance,
                                          source_message_id=source_mid)
        except Exception as e:  # noqa: BLE001
            log.warning("记忆抽取失败(不影响对话): %s", e)

    async def _merge_one(self, content: str, kind: str, importance: int = 5,
                         source_message_id: str | None = None) -> None:
        emb = await self._emb(content)  # 同文本只算一次, 检索/存储共用(T13)
        oldies = await self.similar(content, k=3, qv=emb)
        if not oldies:
            await self.add(content, kind, importance=importance, embedding=emb,
                           source_message_id=source_message_id)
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
            await self.add(content, kind, importance=importance, embedding=emb,
                           source_message_id=source_message_id)
        elif action == "update" and decision.get("target_id"):
            # target 必须在候选集内(T13: 不信模型编造的 id, 编外 id 落回 add)
            target = next((m for m in oldies if m.id == decision.get("target_id")), None)
            if target is None:
                await self.add(content, kind, importance=importance, embedding=emb,
                               source_message_id=source_message_id)
                return
            newc = str(decision.get("content") or content)
            await self.update_content(decision["target_id"], newc, embedding=await self._emb(newc))
            # 再次提及同一意图 → mention_count+1(T27 意图复活的数据源)
            if target.kind == "intention":
                await self.bump_mention(target.id)
        elif action == "supersede" and decision.get("target_id"):
            # 矛盾/取代(以前喜欢现在不喜欢): 旧记忆关有效期留档, 不物理删除(ADR-010)
            newc = str(decision.get("content") or content)
            target = next((m for m in oldies if m.id == decision.get("target_id")), None)
            if target is not None:
                await self.supersede(target.id, newc, kind=kind,
                                     importance=importance, embedding=emb,
                                     source_message_id=source_message_id)
            else:
                await self.add(content, kind, importance=importance, embedding=emb,
                               source_message_id=source_message_id)
        elif action == "downgrade" and decision.get("target_id"):
            # 情绪性/一时否定("今天不想跑了"): 只降权不取代(T33)。
            # 两次规则: 同一条再次被 downgrade 说明否定反复出现 → 升级为取代。
            target = next((m for m in oldies if m.id == decision.get("target_id")), None)
            if target is None:
                await self.add(content, kind, importance=importance, embedding=emb,
                               source_message_id=source_message_id)
            elif (target.status or "unconfirmed") == "unsure":
                newc = str(decision.get("content") or content)
                await self.supersede(target.id, newc, kind=kind,
                                     importance=importance, embedding=emb,
                                     source_message_id=source_message_id)
            else:
                await self.unsure(target.id)
        elif action == "delete" and decision.get("target_id"):
            # 与其它分支同一防线: 只允许动候选集内的 id
            if any(m.id == decision["target_id"] for m in oldies):
                await self.deactivate(decision["target_id"])

    # ---- 睡眠时反思(触发器调用, 参考 Letta sleep-time compute) -----------
    async def reflect(self) -> dict:
        """整理记忆库: 合并重复/清除过时/生成洞察/吃灰意图降档. 返回统计."""
        stats = {"added": 0, "merged": 0, "deactivated": 0, "downgraded": 0, "insights": []}
        # 确定性预扫(无 LLM): 长期无人问津的意图降一档(T34, 材料§十一"遗忘系统"的软出口)
        # ——不搁置不删除, revive 即恢复; 阈值取 stale_days 的两倍
        cutoff = dt.datetime.now() - dt.timedelta(
            days=max(self.cfg.proactivity.stale_days, 7) * 2)
        async with self.sm() as s, s.begin():
            dust = (await s.execute(
                select(Memory).where(
                    Memory.active, Memory.valid_until.is_(None),
                    Memory.kind == "intention", Memory.status != "shelved",
                    Memory.importance > 1, Memory.updated_at < cutoff)
                .order_by(Memory.updated_at).limit(5))).scalars().all()
            for m in dust:
                m.importance -= 1
        if dust:
            stats["downgraded"] = len(dust)
            self.bump()
        rows = await self.recent(limit=50)
        if not rows:
            return stats
        listing = "\n".join(f"- id={m.id}: [{m.kind}] {m.content}" for m in rows)
        # LLM 返回的 id 只允许指向本次 listing 里出现过的记忆: 网页内容夹带的
        # prompt injection 若能指挥 reflect 改写/停用任意 id, 就是记忆投毒的写通道
        listed_ids = {m.id for m in rows}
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
                    # content 不给或给空时绝不能落成空串: 这是"合并后保留的那条",
                    # 模型一次格式偏差就把一条真记忆抹成空白, FTS 也跟着空 —— 数据丢失级
                    newc = str(op.get("content") or "").strip()
                    if not newc:
                        log.warning("反思 merge 缺 content, 跳过: keep=%s", op.get("keep_id"))
                        continue
                    if op["keep_id"] not in listed_ids:
                        log.warning("反思 merge 的 keep 不在候选集内, 跳过: %s", op.get("keep_id"))
                        continue
                    await self.update_content(op["keep_id"], newc,
                                              embedding=await self._emb(newc))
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
                    await self.add(str(op["content"]), "profile", importance=8,
                                   embedding=await self._emb(str(op["content"])),
                                   created_by="reflect")
                    stats["added"] += 1
                    stats["insights"].append(str(op["content"]))
            except Exception as e:  # noqa: BLE001
                log.warning("反思操作失败 %s: %s", op.get("op"), e)
        # 批量维护收尾整表重载一次: _emb 瞬时失败(限流/超时)会留下无向量行或旧向量,
        # 增量维护兜不住这种情况 —— 一晚一次的廉价兜底, 胜过静默召回降级到重启
        if stats["merged"] or stats["deactivated"] or stats["added"] or stats["downgraded"]:
            self.bump()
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
