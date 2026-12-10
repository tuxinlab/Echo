"""记忆引擎(本地实现): 写入/三因子检索/智能体自编辑/抽取合并/反思.

这是 MemoryBackend 协议的内置实现(P2 增加 mem0 后端, 经工厂切换)。
智能体自编辑记忆(remember/recall/forget)参考 MemGPT/Letta,
两阶段抽取合并参考 mem0, 睡眠时反思参考 Letta sleep-time compute。

双时态(ADR-010): 记忆永不物理覆盖——新信息取代旧信息时, 旧行关上
valid_until 留档, 新行带 valid_from 与 supersedes_id 开启新纪元;
常规召回只取现行有效(valid_until IS NULL), 明确问历史时放开。
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import re

import numpy as np
from sqlalchemy import func, or_, select, text, update

from ..config import Config
from ..db import Memory, now
from ..llm import LLMGateway
from . import prompts, scoring
from .text import fts_query, ngrams
from .timeparse import parse_time_hint

log = logging.getLogger("echo.memory")

_FTS_SEARCH = text(
    "SELECT m.id FROM memories m JOIN memories_fts f ON f.rowid = m.rowid "
    "WHERE memories_fts MATCH :q AND m.active = 1 AND m.valid_until IS NULL "
    "ORDER BY rank LIMIT :k"
)
_FTS_SEARCH_HIST = text(
    "SELECT m.id FROM memories m JOIN memories_fts f ON f.rowid = m.rowid "
    "WHERE memories_fts MATCH :q AND m.active = 1 "
    "ORDER BY rank LIMIT :k"
)

SHELVE_AUTO_THRESHOLD = 2  # 连续放下 N 次 → 自动 shelved(T34 意图生命周期)

# 矛盾扫描(⑤): 相似度 ≥ 此值视为"疑似同一事实的两种说法", 交 LLM 裁决
CONFLICT_SIM = 0.62
CONFLICT_PAIR_CAP = 10    # 单轮最多送裁的对子(反思是一晚一次的廉价维护, 不是全量审计)
CONFLICT_SCAN_POOL = 800  # 只扫最近活跃的 N 条(全库两两比较没必要, 老记忆由轮转复审覆盖)

# 时间语义(T42): 查询带时间词("上周说的""三天前聊的")时的加权
TIME_MATCH_BOOST = 1.8    # 参照时间落在查询时间窗内
TIME_MISS_PENALTY = 0.6   # 窗外软惩罚 —— 不硬过滤: "上周"的边界本来就模糊, 清零会把
                          # 8 天前的真命中也杀掉; 时近性因子已经在压旧记忆, 这里只管窗外降噪
TIME_CANDS_WIDEN = 3      # 带时间词时候选池从 top-2k 扩到 top-3k: 让窗内的深位候选有翻身机会


class MemoryEngine:
    def __init__(self, cfg: Config, gateway: LLMGateway, sessionmaker,
                 backfill_missing: bool = True):
        self.cfg = cfg
        self.gw = gateway
        self.sm = sessionmaker
        # T58: 启动巡检是否为"从没有过向量"的现行记忆补算 embedding。local 引擎开启
        # (中途才配置 embedding 的用户, 关键词时期的历史记忆不再永远缺席语义召回);
        # mem0 后端的目录账本按设计不存向量, 构造时关掉。
        self._backfill_missing = backfill_missing
        self._cache: list = []   # (mid, 指纹, vec) 三元组, 增量维护
        # 进程启动时缓存同样「未加载」: 首次检索整表重载, 重载前的写入不进半空索引 ——
        # 否则重启后首次写入先于首次检索(链接摄取/MCP 记忆都是这个顺序)时,
        # 只有这一条会进索引, 库里既有的向量行全部丢出语义召回。
        self._cache_loaded = False
        self._mat: tuple | None = None  # 矩阵化视图 (ids, N×D 矩阵): 写路径置脏, 查询重建
        self._reembed_task: asyncio.Task | None = None

    def _fingerprint(self) -> str | None:
        """写入向量时盖上生成模型的指纹: 换 embedding 模型后旧向量不可比, 据此检测并重嵌。"""
        return self.cfg.embedding.model or None

    # ---- 写入 -------------------------------------------------------
    def bump(self) -> None:
        """整表失效缓存(逃生舱): 批量维护后调用, 下次查询整表重载。

        置「未加载」标记: bump 之后缓存是空的, 此时若并发写入走 _cache_add 增量维护,
        半空缓存会被 _vectors() 当完整索引用 —— 整库的语义召回静默失效。
        未加载期间一切增量维护不写, 全量重载自会把 DB 真值(含新行)装回来并复位标记。"""
        self._cache = []
        self._mat = None
        self._cache_loaded = False

    def _cache_add(self, mid: str, embedding) -> None:
        if embedding is None or not self._cache_loaded:
            return
        vec = np.asarray(embedding, dtype=np.float32)
        self._cache.append((mid, self._fingerprint(), vec))
        self._mat = None

    def _cache_drop(self, mid: str) -> None:
        if not self._cache_loaded:
            return
        self._cache = [x for x in self._cache if x[0] != mid]
        self._mat = None

    def _cache_replace(self, mid: str, embedding) -> None:
        # 只替换已在缓存里的条目: update_content 也可能被用于非 active 记忆,
        # 那种情况不该因为换了向量就进缓存; 不在缓存里的等下次整表重载自然跟上
        if not self._cache_loaded:
            return
        vec = np.asarray(embedding, dtype=np.float32)
        self._cache = [(mid, self._fingerprint(), vec) if x[0] == mid else x
                       for x in self._cache]
        self._mat = None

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
            m.embedding_model = self._fingerprint()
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
                new.embedding_model = self._fingerprint()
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

    async def by_ref(self, ref: str) -> Memory | None:
        """按完整 id 或 8 位短前缀解析(对话内引用徽章只带短 id)。

        前缀命中多条 → 返回 None(宁可不动手, 也不改错记忆)。
        """
        ref = (ref or "").strip()
        if not ref:
            return None
        async with self.sm() as s:
            row = await s.get(Memory, ref)
            if row:
                return row
            rows = (await s.execute(
                select(Memory).where(func.lower(Memory.id).like(f"{ref.lower()}%"))
                .limit(2))).scalars().all()
            return rows[0] if len(rows) == 1 else None

    # ---- 向量指纹维护: 换 embedding 模型后的自动迁移 + 缺失向量的回填 ------
    def _embed_todo(self, model: str) -> list:
        """启动巡检的待处理条件: 现行有效记忆里向量指纹与当前模型不符的行;
        开启回填时还包括从没有过向量的行(T58)。"""
        stale = or_(Memory.embedding_model.is_(None), Memory.embedding_model != model)
        current = [Memory.active, Memory.valid_until.is_(None)]
        if self._backfill_missing:
            # 空白内容不进队列: 没有语义可补; 端点若拒绝空输入, 还会连带整批记忆永远补不上
            return [*current, func.trim(Memory.content, " \t\r\n\f\v\u3000\xa0\u202f") != "",
                    or_(Memory.embedding.is_(None), stale)]
        # 不回填: 没有向量的行不算"指纹不符"(它的 embedding_model 必为空), 只迁移有向量的
        return [*current, Memory.embedding.is_not(None), stale]

    async def embedding_mismatch(self) -> int:
        """现行记忆里向量缺失(开启回填时)或指纹与当前 embedding 模型不符的条数(0=健康)。"""
        if not self.cfg.embedding_ready:
            return 0
        async with self.sm() as s:
            return int((await s.execute(
                select(func.count()).select_from(Memory)
                .where(*self._embed_todo(self.cfg.embedding.model)))).scalar() or 0)

    async def reembed_mismatched(self, batch_size: int = 32) -> int:
        """把待补齐的现行记忆(向量缺失或指纹不符)按当前模型批量重嵌。返回实际写回条数。

        每批: 先取 (id, content) 快照 → 会话外调 embedding → 条件写回。三道防线(对抗评审发现的三类问题):
        - updated_at 显式钉住原值: 补向量是维护不是活跃度 —— stale/trends/时近性半衰期都拿
          它当「最近活跃」, 刷成现在会把旧记忆伪装成新话题(会话重命名同款先例, sessions.py);
        - WHERE content 未被并发改过才写: 批次等 embedding 的几秒里 update_content 若已
          提交新内容+新向量, 回填的旧内容向量不得盖掉它;
        - 返回条数与输入不符(空清单/缺条目) → 告警停机: 按位 zip 会错配, fixed 会虚报,
          返回 [] 时同一批还会被无限重选。某行被端点永久拒绝时每次启动停在同一批(告警可见)。
        端点不可用(返回 None) → 停在已完成处, 下次启动续跑。
        """
        model = self.cfg.embedding.model
        fixed = 0
        while True:
            async with self.sm() as s:
                rows = (await s.execute(
                    select(Memory.id, Memory.content).where(*self._embed_todo(model))
                    .limit(batch_size))).all()
            if not rows:
                return fixed
            vecs = await self.gw.embed([r.content for r in rows])
            if vecs is None:
                log.warning("记忆补齐中断(embedding 调用失败), 已完成 %d 条, 下次启动继续", fixed)
                return fixed
            if len(vecs) != len(rows):
                log.warning("记忆补齐中断(embedding 返回 %d 条, 期望 %d), 已完成 %d 条, 下次启动继续",
                            len(vecs), len(rows), fixed)
                return fixed
            done = 0
            async with self.sm() as s, s.begin():
                for r, v in zip(rows, vecs, strict=True):
                    res = await s.execute(
                        update(Memory).where(
                            Memory.id == r.id, Memory.content == r.content,
                            Memory.active, Memory.valid_until.is_(None))
                        .values(embedding=v.tobytes(), embedding_model=model,
                                updated_at=Memory.updated_at))
                    done += res.rowcount or 0
            fixed += done
            self.bump()  # 指纹更新了, 旧缓存整体作废(下次查询整表重载)
            log.info("记忆补齐进度: 已完成 %d 条 → %s", fixed, model)

    def start_embedding_maintenance(self) -> None:
        """启动时后台巡检: 向量指纹不符的重嵌 + 从没有过向量的现行记忆回填(T58)。
        分批与请求并发安全; 端点不可用则停在中断处, 下次启动续跑。"""
        if self._reembed_task and not self._reembed_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            log.debug("无事件循环, 跳过向量指纹巡检(正常调用点是 lifespan)")
            return
        self._reembed_task = loop.create_task(self._reembed_job())

    async def _reembed_job(self) -> None:
        try:
            n = await self.embedding_mismatch()
            if not n:
                return
            log.warning("检测到 %d 条现行记忆的向量缺失或与当前 embedding 模型(%s)不符, "
                        "开始后台补齐; 完成前这些记忆暂不参与向量检索(FTS 照常)",
                        n, self.cfg.embedding.model)
            fixed = await self.reembed_mismatched()
            remaining = await self.embedding_mismatch()
            if remaining:
                # 不比 fixed 和 n: 等待 embedding 期间并发写入可能已把部分行补上向量,
                # 条件写让行数对不上 —— 账要以「现在还欠多少」为准
                log.warning("记忆补齐未完成: %d 条待处理, 下次启动续跑", remaining)
            else:
                log.info("记忆补齐完成: %d 条已按 %s 生成向量", fixed, self.cfg.embedding.model)
        except Exception as e:  # noqa: BLE001  后台维护失败不影响启动
            log.warning("记忆巡检任务失败(下次启动重试): %s", e)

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
                m.embedding_model = self._fingerprint()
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
        model = self.cfg.embedding.model
        if self._cache and self._cache_loaded:
            # 增量缓存可能带着旧模型的向量(运行中换 embedding 模型): 校验指纹并剔除,
            # 否则旧语义空间的向量会混进余弦比较
            kept = [x for x in self._cache if x[1] == model]
            if len(kept) != len(self._cache):
                self._cache = kept
                self._mat = None
            if self._mat is None and self._cache:
                self._mat = ([x[0] for x in self._cache],
                             np.stack([x[2] for x in self._cache]))
            if self._mat is not None:
                return self._mat
            # 缓存被指纹过滤清空 → 落到下面的整表重载
        async with self.sm() as s:
            # 只缓存现行有效(valid_until 只会被写成过去时刻, 故 IS NULL ≡ 当前有效)
            conds = [Memory.active, Memory.valid_until.is_(None),
                     Memory.embedding.is_not(None)]
            # 指纹不符的向量属于另一个语义空间(维度碰巧相同也不可比), 不进缓存——
            # 由重嵌任务迁移回当前模型; 迁移完成前这些记忆靠 FTS/LIKE 检索
            if model:
                conds.append(Memory.embedding_model == model)
            rows = (await s.execute(
                select(Memory.id, Memory.embedding).where(*conds)
            )).all()
        triples = [(r.id, model, np.frombuffer(r.embedding, dtype=np.float32))
                   for r in rows]
        self._cache = triples
        self._mat = (([t[0] for t in triples], np.stack([t[2] for t in triples]))
                     if triples else ([], np.zeros((0, 0), dtype=np.float32)))
        # 全量重载完成, 增量维护恢复: 漏了这一步, 标记永远是 False,
        # 每次检索都退化成全量重载(O(N)/次), 增量维护形同虚设
        self._cache_loaded = True
        # 全量重载完成, 增量维护恢复: 漏了这一步, 标记永远 False,
        # 每次检索都退化成全量重载(O(N)/次), 增量维护形同虚设
        # 全量重载完成, 增量维护恢复: 漏了这一步, 第一次 bump 之后标记永远是 False,
        # 本进程内新写记忆进不了索引、被取代的旧记忆继续被召回 —— 这条回归真的发生过
        return self._mat

    async def search(self, query: str, k: int = 6, qv=None,
                     include_expired: bool = False) -> list:
        """混合检索(T37): 向量与 FTS 两路各取候选, 双路都有结果时融合重排, 再回退 LIKE.

        - embedding 未配置/失败 → 纯 FTS(时近+重要), 与旧版一致
        - 只有向量命中 → 三因子重排; 只有关键词命中 → FTS 排序, 均与旧版一致
        - 双路都有 → 融合: 向量命中用余弦当相关度, 仅 FTS 命中按名次折算递减相关度
          (scoring.kw_rel), 双榜命中再小幅加分(两路独立证据)。专有名词/人名这类
          低语义密度词靠关键词捞回, 不再被余弦阈值一票否决
        向量路一次 matmul 出全部余弦(T41): 缓存维护成 N×D 矩阵, 查询是纯 BLAS。
        qv: 调用方已算好的查询向量 —— 合并管线里同文本只 embed 一次(T13)。
        include_expired: 放开有效性过滤, 供"我以前是不是…"类历史问题(T30)。
        """
        # embed 先行: embedding 端点慢(重试最长 3×60s)时不能占着连接池槽位干等网络,
        # 否则并发召回会和聊天落库/Today/调度器抢连接
        if qv is None and self.cfg.embedding_ready:
            qv = await self.gw.embed_one(query)
        thr = self.cfg.memory.vector_threshold
        # 时间语义(T42): "上周说的那个""三天前聊的" → 时间窗加权, occurred_at 首次参与排序
        thint = parse_time_hint(query)
        cut = k * (TIME_CANDS_WIDEN if thint else 2)
        async with self.sm() as s:
            # ---- 向量路: (mid, 余弦) 列表, 一次矩阵乘法 ----
            vec_score: dict[str, float] = {}
            if qv is not None:
                if include_expired:
                    # 历史检索: 全量向量(含已失效)暴力扫, 命中后不过滤有效期;
                    # 指纹不符/未知模型的一律不比(旧语义空间), 由重嵌任务收敛
                    conds = [Memory.active, Memory.embedding.is_not(None)]
                    if self.cfg.embedding.model:
                        conds.append(Memory.embedding_model == self.cfg.embedding.model)
                    rows = (await s.execute(
                        select(Memory.id, Memory.embedding).where(*conds))).all()
                    sel = [(r.id, np.frombuffer(r.embedding, dtype=np.float32))
                           for r in rows]
                    sel = [(i, v) for i, v in sel if len(v) == len(qv)]
                    if sel:
                        rels = np.stack([v for _, v in sel]) @ np.asarray(qv, dtype=np.float32)
                        hit = np.nonzero(rels > thr)[0]
                        top = hit[np.argsort(-rels[hit])][:cut]
                        vec_score = {sel[i][0]: float(rels[i]) for i in top}
                else:
                    ids, mat = await self._vectors()
                    if len(ids) and mat.shape[1] == len(qv):
                        rels = mat @ np.asarray(qv, dtype=np.float32)
                        hit = np.nonzero(rels > thr)[0]
                        top = hit[np.argsort(-rels[hit])][:cut]
                        vec_score = {ids[i]: float(rels[i]) for i in top}
            # ---- FTS 路: 按 rank 排的 id 列表 ----
            fts_ids: list[str] = []
            fq = fts_query(query)
            if fq:
                try:
                    stmt = _FTS_SEARCH_HIST if include_expired else _FTS_SEARCH
                    fts_ids = list((await s.execute(
                        stmt, {"q": fq, "k": cut})).scalars().all())
                except Exception as e:  # noqa: BLE001
                    log.warning("FTS 查询失败: %s", e)
                    fts_ids = []
            # ---- 融合/回退 ----
            if not vec_score and not fts_ids:
                return await self._like_fallback(s, query, k, include_expired)
            if not fts_ids:  # 纯向量(查询解析不出关键词, 或 FTS 零命中)
                return await self._vector_only(s, vec_score, k, include_expired, thint)
            if not vec_score:  # 纯关键词: 无相关度信号, 用时近性+重要性(旧版口径)
                return await self._fts_only(s, fts_ids, k, include_expired, thint)
            return await self._hybrid(s, vec_score, fts_ids, k, include_expired, thint)

    @staticmethod
    def _t_factor(m: Memory, thint) -> float:
        """时间窗加权(T42)。参照时间 occurred_at 优先, 未知回退 created_at ——
        "X时间说的"指这件事被说出口的时候。窗外软惩罚不清零(见 TIME_MISS_PENALTY)。"""
        if thint is None:
            return 1.0
        ref = m.occurred_at or m.created_at
        if ref and thint[0] <= ref < thint[1]:
            return TIME_MATCH_BOOST
        return TIME_MISS_PENALTY

    async def _vector_only(self, s, vec_score: dict, k: int,
                           include_expired: bool, thint=None) -> list:
        """只有向量命中: 三因子重排(常规)或按余弦直排(历史检索, 不乘 trust)."""
        rows = (await s.execute(
            select(Memory).where(Memory.id.in_(list(vec_score)), Memory.active)
        )).scalars().all()
        if include_expired:
            out = sorted(((m, vec_score[m.id] * self._t_factor(m, thint))
                          for m in rows if m.id in vec_score),
                         key=lambda x: -x[1])
            return out[:k]
        out = [(m, scoring.combined(vec_score[m.id], m) * self._t_factor(m, thint))
               for m in rows]
        out.sort(key=lambda x: -x[1])
        return out[:k]

    async def _fts_only(self, s, fts_ids: list, k: int,
                        include_expired: bool, thint=None) -> list:
        """只有关键词命中(未配 embedding): 时近性+重要性, 历史检索不乘 trust(T33 修订)."""
        rows = (await s.execute(
            select(Memory).where(Memory.id.in_(fts_ids))
        )).scalars().all()
        out = [(m, (0.5 * scoring.recency(m.updated_at)
                    + 0.5 * m.importance / 10.0)
                * (1.0 if include_expired else scoring.trust(m))
                * self._t_factor(m, thint))
               for m in rows]
        out.sort(key=lambda x: -x[1])
        return out[:k]

    async def _hybrid(self, s, vec_score: dict, fts_ids: list, k: int,
                      include_expired: bool, thint=None) -> list:
        """双路融合: 关键词名次折算相关度补齐"仅 FTS 命中"的相关度信号,
        双榜命中加独立证据加分。常规检索走三因子, 历史检索只看主题命中(T33 修订)。"""
        rows = (await s.execute(
            select(Memory).where(Memory.id.in_(list(vec_score) + list(fts_ids)),
                                 Memory.active)
        )).scalars().all()
        fts_rank = {mid: i for i, mid in enumerate(fts_ids)}
        total = len(fts_ids)
        out = []
        for m in rows:
            rel = vec_score.get(m.id)
            kw = (scoring.kw_rel(fts_rank[m.id], total)
                  if m.id in fts_rank else None)
            if rel is not None:
                eff, bonus = rel, (scoring.HYBRID_DUAL_BONUS if kw is not None else 0.0)
            else:
                eff, bonus = kw, 0.0
            score = (eff + bonus if include_expired
                     else scoring.combined(eff, m) + bonus)
            out.append((m, score * self._t_factor(m, thint)))
        out.sort(key=lambda x: -x[1])
        return out[:k]

    @staticmethod
    async def _like_fallback(s, query: str, k: int, include_expired: bool) -> list:
        """LIKE 兜底: 单字中文("猫")无法命中 bigram 索引时的最后防线"""
        if not query.strip():
            return []
        conds = [Memory.active, Memory.content.like(f"%{query[:64]}%")]
        if not include_expired:
            conds.append(Memory.valid_until.is_(None))
        rows = (await s.execute(
            select(Memory).where(*conds)
            .order_by(Memory.updated_at.desc()).limit(k)
        )).scalars().all()
        return [(m, 0.0) for m in rows]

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
    async def review_set(self, limit: int = 25) -> list:
        """整理候选(轮转复审): 最新的一半 + 最久未复审的一半。

        只看 recent(50) 会让老记忆永远进不了整理视野——库越大, 重复/过时积得越多;
        两半拼起来既盯得住新进来的, 又能把最久没人看的老账翻出来。
        """
        async with self.sm() as s:
            newest = (await s.execute(
                select(Memory).where(Memory.active, Memory.valid_until.is_(None))
                .order_by(Memory.updated_at.desc()).limit(limit))).scalars().all()
            picked = {m.id for m in newest}
            oldest_review = (await s.execute(
                select(Memory).where(Memory.active, Memory.valid_until.is_(None),
                                     Memory.id.not_in(picked))
                .order_by(Memory.last_reviewed_at.is_not(None),  # 从未复审过的最先
                          Memory.last_reviewed_at, Memory.updated_at.desc())
                .limit(limit))).scalars().all()
            return list(newest) + list(oldest_review)

    async def mark_reviewed(self, ids) -> None:
        """复审标记: 本轮整理覆盖过的记忆刷 last_reviewed_at(轮转的游标)。"""
        ids = [i for i in ids if i]
        if not ids:
            return
        async with self.sm() as s, s.begin():
            await s.execute(update(Memory).where(Memory.id.in_(ids))
                            .values(last_reviewed_at=now()))

    async def _sweep_conflicts(self) -> int:
        """矛盾扫描: 向量相近(同一话题)但说法冲突的对子交 LLM 裁决 → supersede。

        merge 时 similar() 没命中旧记忆的矛盾会漏网并长期并存——两条都能被召回,
        互相打架。取代链上的新旧两版天然相似但不矛盾, 按 supersedes_id 排除。
        只扫当前模型指纹的向量(换模型迁移期间新旧向量不可比)。
        """
        if not self.cfg.embedding_ready:
            return 0
        model = self.cfg.embedding.model
        async with self.sm() as s:
            rows = (await s.execute(
                select(Memory).where(Memory.active, Memory.valid_until.is_(None),
                                     Memory.embedding.is_not(None))
                .order_by(Memory.updated_at.desc()).limit(CONFLICT_SCAN_POOL)
            )).scalars().all()
        pool = []
        for m in rows:
            if m.embedding_model and m.embedding_model != model:
                continue
            v = np.frombuffer(m.embedding, dtype=np.float32)
            pool.append((m, v))
        pairs: list[tuple[float, Memory, Memory]] = []
        for i in range(len(pool)):
            mi, vi = pool[i]
            for j in range(i + 1, len(pool)):
                mj, vj = pool[j]
                if len(vi) != len(vj):
                    continue
                if mi.supersedes_id == mj.id or mj.supersedes_id == mi.id:
                    continue  # 取代链新旧两版相似是应当的
                rel = float(np.dot(vi, vj))  # 网关侧已归一化, 点积=余弦
                if rel >= CONFLICT_SIM:
                    pairs.append((rel, mi, mj))
            if len(pairs) >= CONFLICT_PAIR_CAP * 4:
                break
        if not pairs:
            return 0
        pairs.sort(key=lambda x: -x[0])
        pairs = pairs[:CONFLICT_PAIR_CAP]
        pair_ids = {m.id for _, a, b in pairs for m in (a, b)}
        listing = "\n".join(
            f"{i + 1}. A(id={a.id}): {a.content}\n   B(id={b.id}): {b.content}"
            for i, (_, a, b) in enumerate(pairs))
        try:
            raw = await self.gw.complete(
                [{"role": "system", "content": prompts.CONFLICT_SYSTEM},
                 {"role": "user", "content": f"记忆对:\n{listing}"}],
                temperature=0.1)
            verdicts = self._parse_json_array(raw)
        except Exception as e:  # noqa: BLE001
            log.warning("矛盾裁决失败(不影响整理): %s", e)
            return 0
        fixed = 0
        for v in verdicts[:CONFLICT_PAIR_CAP]:
            try:
                old_id = str(v.get("old_id") or "")
                new_id = str(v.get("new_id") or "")
                content = str(v.get("content") or "").strip()
                # id 只允许指向本次送裁的对子: 与 reflect 同一道防线
                if (not content or old_id == new_id
                        or old_id not in pair_ids or new_id not in pair_ids):
                    continue
                if await self.supersede(old_id, content,
                                        embedding=await self._emb(content)):
                    fixed += 1
            except Exception as e:  # noqa: BLE001
                log.warning("矛盾处理失败: %s", e)
        if fixed:
            log.info("矛盾扫描: 裁决并取代 %d 条", fixed)
        return fixed

    async def reflect(self) -> dict:
        """整理记忆库: 合并重复/清除过时/生成洞察/吃灰意图降档/矛盾裁决. 返回统计."""
        stats = {"added": 0, "merged": 0, "deactivated": 0, "downgraded": 0,
                 "conflicts": 0, "insights": []}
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
        rows = await self.review_set(limit=25)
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
        # 本轮 listing 里出现过的都算复审过了(轮转游标): 下次整理换一批最久没看的
        await self.mark_reviewed(listed_ids)
        stats["conflicts"] = await self._sweep_conflicts()
        # 批量维护收尾整表重载一次: _emb 瞬时失败(限流/超时)会留下无向量行或旧向量,
        # 增量维护兜不住这种情况 —— 一晚一次的廉价兜底, 胜过静默召回降级到重启
        if (stats["merged"] or stats["deactivated"] or stats["added"]
                or stats["downgraded"] or stats["conflicts"]):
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
