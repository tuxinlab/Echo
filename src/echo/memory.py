"""记忆引擎: 抽取(mem0式两阶段) + 三因子检索(相关度/时近性/重要性) + 反思整理.

检索打分参考斯坦福 Generative Agents: score = 0.6*相关度 + 0.25*时近性 + 0.15*重要性,
时近性按 7 天半衰期指数衰减. 智能体自编辑记忆(remember/recall/forget)参考 MemGPT/Letta.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re

import numpy as np
from sqlalchemy import select, text, update

from .config import Config
from .db import Memory, now
from .llm import LLMGateway

log = logging.getLogger("echo.memory")

EXTRACT_SYSTEM = """你是记忆抽取器。从对话中抽取值得长期记住的用户信息：稳定偏好与特质(kind=profile)、\
事实/计划/经历(kind=fact)、碎片素材如图片或链接的内容描述(kind=episode)。
要求：每条一句话、以用户为主体、独立可读；不要抽取寒暄和临时信息。
importance 为 1-10 的整数：核心信息(工作、亲密关系、重大计划)给 7-10，一般偏好 4-6，琐事 1-3。
只输出 JSON 数组（无其他文字），形如：
[{{"content": "用户喜欢周末徒步", "kind": "profile", "importance": 6}}]
没有值得记的就输出 []。最多输出 {max_items} 条。"""

MERGE_SYSTEM = """你是记忆合并器。给你一条"新记忆"和若干条"相似旧记忆"，裁决一个动作，只输出 JSON：
- 新信息是全新的 → {"action":"add"}
- 新信息与旧记忆重复或可合并 → {"action":"update","target_id":"旧记忆id","content":"合并后的完整内容"}
- 新信息说明旧记忆已失效（如换了工作/城市） → {"action":"delete","target_id":"旧记忆id"}
- 无保留价值 → {"action":"none"}
content 保留完整信息、一句话、以用户为主体。"""

REFLECT_SYSTEM = """你是记忆整理器(睡眠时反思)。给你用户的记忆库清单，请整理：
1. merge: 语义重复的记忆 → 保留一条合并后的完整版本, 被合并的标记 deactivate
2. stale: 明显过时失效的记忆 → deactivate (只处理有明确过时依据的, 拿不准就保留)
3. insight: 从多条记忆归纳出 1-3 条更高层的洞察(如"用户最近一个月都在推进X项目"), kind=profile, importance 8
只输出 JSON 数组, 每项形如：
[{"op":"merge","keep_id":"..","content":"合并后内容","drop_ids":[".."]},
 {"op":"stale","drop_ids":[".."]},
 {"op":"insight","content":".."}]
最多 10 项, 没有需要整理的就输出 []。"""

_ASCII_WORD = re.compile(r"[a-z0-9]+")
_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")

W_RELEVANCE, W_RECENCY, W_IMPORTANCE = 0.6, 0.25, 0.15
HALF_LIFE_HOURS = 168.0  # 7天


def ngrams(s: str) -> str:
    """FTS 索引文本: 英文按词、中文按二元组, 空格分隔."""
    s = s.lower()
    toks: list[str] = _ASCII_WORD.findall(s)
    for run in _CJK_RUN.findall(s):
        if len(run) == 1:
            toks.append(run)
        else:
            toks.extend(run[i:i + 2] for i in range(len(run) - 1))
    return " ".join(toks)


def fts_query(q: str) -> str:
    """查询词同样 bigram 化, 每个 token 加引号防语法错误, AND 连接."""
    toks = ngrams(q).split()
    return " AND ".join(f'"{t}"' for t in toks[:12]) or '""'


_FTS_SEARCH = text(
    "SELECT m.id FROM memories m JOIN memories_fts f ON f.rowid = m.rowid "
    "WHERE memories_fts MATCH :q AND m.active = 1 ORDER BY rank LIMIT :k"
)


def _recency(updated_at: dt.datetime) -> float:
    hours = max((now() - updated_at).total_seconds() / 3600.0, 0.0)
    return 0.5 ** (hours / HALF_LIFE_HOURS)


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
                  importance: int = 5) -> str:
        m = Memory(content=content, kind=kind, source_message_id=source_message_id,
                   importance=max(1, min(10, int(importance))))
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

    @staticmethod
    def _combined(rel: float, m: Memory) -> float:
        return (W_RELEVANCE * rel + W_RECENCY * _recency(m.updated_at)
                + W_IMPORTANCE * (m.importance / 10.0))

    async def search(self, query: str, k: int = 6) -> list:
        """向量优先(相关度*0.6+时近*0.25+重要*0.15), 未配置/失败回退 FTS(时近+重要)."""
        async with self.sm() as s:
            qv = await self.gw.embed_one(query) if self.cfg.embedding_ready else None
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
                    out = [(by_id[mid], self._combined(rel, by_id[mid]))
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
                    out = [(m, 0.5 * _recency(m.updated_at) + 0.5 * m.importance / 10.0)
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

    async def similar(self, content: str, k: int = 3) -> list:
        res = await self.search(content, k=k)
        return [m for m, _ in res]

    async def profiles(self) -> list:
        async with self.sm() as s:
            return list((await s.execute(
                select(Memory).where(Memory.active, Memory.kind == "profile")
                .order_by(Memory.updated_at.desc()).limit(30)
            )).scalars().all())

    async def recent(self, limit: int = 50, q: str | None = None) -> list:
        async with self.sm() as s:
            base = select(Memory).where(Memory.active)
            if q:
                base = base.where(Memory.content.like(f"%{q}%"))
            stmt = base.order_by(Memory.updated_at.desc()).limit(limit)
            return list((await s.execute(stmt)).scalars().all())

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
                  "content": EXTRACT_SYSTEM.format(max_items=self.cfg.memory.max_candidates)},
                 {"role": "user", "content": convo}],
                temperature=0.2)
            candidates = self._parse_json_array(raw)
            for c in candidates[: self.cfg.memory.max_candidates]:
                content = str(c.get("content", "")).strip()
                kind = c.get("kind") if c.get("kind") in ("fact", "profile", "episode") else "fact"
                try:
                    importance = int(c.get("importance", 5))
                except (TypeError, ValueError):
                    importance = 5
                if content:
                    await self._merge_one(content, kind, importance)
        except Exception as e:  # noqa: BLE001
            log.warning("记忆抽取失败(不影响对话): %s", e)

    async def _merge_one(self, content: str, kind: str, importance: int = 5) -> None:
        oldies = await self.similar(content, k=3)
        if not oldies:
            await self.add(content, kind, importance=importance,
                           embedding=await self._emb(content))
            return
        listing = "\n".join(f"- id={m.id}: {m.content}" for m in oldies)
        try:
            raw = await self.gw.complete(
                [{"role": "system", "content": MERGE_SYSTEM},
                 {"role": "user",
                  "content": f"新记忆: {content}\n相似旧记忆:\n{listing}"}],
                temperature=0.1)
            decision = self._parse_json_obj(raw)
        except Exception:  # noqa: BLE001
            decision = {"action": "add"}
        action = decision.get("action", "add")
        if action == "add":
            await self.add(content, kind, importance=importance,
                           embedding=await self._emb(content))
        elif action == "update" and decision.get("target_id"):
            newc = str(decision.get("content") or content)
            await self.update_content(decision["target_id"], newc, embedding=await self._emb(newc))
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
                [{"role": "system", "content": REFLECT_SYSTEM},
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
