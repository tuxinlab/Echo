"""mem0 后端测试: 事件同步/检索重排/自编辑工具/工厂切换(全程不触网)."""
import inspect
import uuid

import pytest
from sqlalchemy import select

from conftest import FakeGateway, make_test_cfg
from echo.db import Memory
from echo.memory import create_memory_backend
from echo.memory.engine import MemoryEngine
from echo.memory.mem0_backend import Mem0Backend


def _mid() -> str:
    return uuid.uuid4().hex


class FakeAsyncMemory:
    """mem0 AsyncMemory 替身: 记录调用, 返回脚本化结果."""

    def __init__(self):
        self.add_calls: list[dict] = []
        self.search_results: list[dict] = []
        self.deleted: list[str] = []
        self._seq = 0

    async def add(self, messages, *, user_id=None, metadata=None, infer=True, **kw):
        self.add_calls.append({"messages": messages, "user_id": user_id,
                               "metadata": metadata, "infer": infer})
        self._seq += 1
        mid = _mid()
        if infer:
            return {"results": [
                {"id": mid, "memory": str(messages[0]["content"])[:20], "event": "ADD"},
                {"id": _mid(), "memory": "(旧)", "event": "NONE"},
            ]}
        return {"results": [{"id": mid, "memory": messages[0]["content"],
                             "event": "ADD", "metadata": metadata}]}

    async def search(self, query, *, top_k=20, filters=None, **kw):
        assert filters and "user_id" in filters
        return {"results": self.search_results}

    async def delete(self, memory_id):
        self.deleted.append(memory_id)


@pytest.fixture
async def env(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    fake = FakeAsyncMemory()
    backend = Mem0Backend(cfg, gw, db, fake)
    return backend, fake, db


class TestEventSync:
    async def test_extract_creates_catalog_rows(self, env):
        backend, fake, db = env
        await backend.extract_from_conversation([
            {"role": "user", "content": "我养了一只叫橘子的猫"},
            {"role": "assistant", "content": "记住啦"},
        ])
        async with db() as s:
            rows = list((await s.execute(select(Memory))).scalars().all())
        assert len(rows) == 1
        assert rows[0].mem0_id and rows[0].kind == "fact"
        assert len(fake.add_calls) == 1 and fake.add_calls[0]["infer"] is True

    async def test_explicit_add_preserves_metadata(self, env):
        backend, fake, db = env
        mid = await backend.add("用户喜欢周末徒步", "profile", importance=8)
        assert mid
        async with db() as s:
            row = await s.get(Memory, mid)
        assert row.mem0_id and row.kind == "profile" and row.importance == 8
        call = fake.add_calls[0]
        assert call["infer"] is False          # 原文入库, 不经 LLM 改写
        assert call["metadata"] == {"kind": "profile", "importance": 8,
                                     "source_message_id": None}


class TestSearch:
    async def test_rerank_with_catalog_metadata(self, env):
        backend, fake, db = env
        # 一条有目录(新+重要), 一条只有影子(mem0 命中但目录缺失)
        fake.search_results = [
            {"id": "shadow-1", "memory": "影子记忆", "score": 0.9},
        ]
        await backend.add("用户在推进 Echo 项目", "fact", importance=9)
        hit_row = None
        async with db() as s:
            hit_row = (await s.execute(select(Memory))).scalars().first()
        fake.search_results = [
            {"id": hit_row.mem0_id, "memory": hit_row.content, "score": 0.5},
            {"id": "shadow-1", "memory": "影子记忆", "score": 0.55},
        ]
        hits = await backend.search("Echo 项目", k=2)
        # 0.6*0.5+0.25*时近(~1)+0.15*0.9 ≈ 0.885 > 0.55 → 元数据加成让目录行反超
        assert hits[0][0].content == hit_row.content
        assert hits[1][0].content == "影子记忆"

    async def test_fallback_to_local_when_mem0_empty(self, env):
        backend, fake, db = env
        fake.search_results = []
        await backend.local.add("关键词样品独一份", "fact", importance=5)
        hits = await backend.search("样品独一份", k=3)
        assert hits and hits[0][0].content == "关键词样品独一份"


class TestAgentTools:
    async def test_forget_propagates_to_mem0(self, env):
        backend, fake, db = env
        mid = await backend.add("用户在学吉他", "fact", importance=5)
        async with db() as s:
            mem0_id = (await s.get(Memory, mid)).mem0_id
        r = await backend.agent_forget("吉他")
        assert r["ok"] is True
        assert mem0_id in fake.deleted
        async with db() as s:
            row = await s.get(Memory, mid)
        assert row.active is False

    async def test_remember_falls_back_when_mem0_raises(self, env):
        backend, fake, db = env

        async def boom(*a, **kw):
            raise RuntimeError("ollama down")
        fake.add = boom
        r = await backend.agent_remember("用户搬家了", "fact", 7)
        assert r["ok"] is True
        async with db() as s:
            row = (await s.execute(select(Memory))).scalars().first()
        assert row.content == "用户搬家了" and row.mem0_id is None


class TestFactory:
    async def test_local_by_default(self, tmp_path, db):
        cfg = make_test_cfg(tmp_path)
        gw = FakeGateway(cfg)
        assert type(create_memory_backend(cfg, gw, db)) is not Mem0Backend

    async def test_mem0_requires_embedding(self, tmp_path, db):
        cfg = make_test_cfg(tmp_path)  # embedding disabled in test cfg
        cfg.memory.backend = "mem0"
        gw = FakeGateway(cfg)
        # 未配置 embedding → 回退 local, 且不抛异常
        assert type(create_memory_backend(cfg, gw, db)) is not Mem0Backend

    async def test_app_state_picks_backend_through_factory(self, tmp_path):
        """AppState 绕开工厂 = config.memory.backend 形同虚设(曾就是如此)."""
        from echo.api.state import AppState
        from echo.memory.engine import MemoryEngine

        cfg = make_test_cfg(tmp_path)
        st = AppState(cfg)
        try:
            assert isinstance(st.memory, MemoryEngine)
            assert st.chat.memory is st.memory  # 路由/对话共用同一实例
        finally:
            await st.engine.dispose()


# 运行时真实调用面(api/services 里的 st.memory.X)——签名不齐在 mem0 模式下就是 500
PROTOCOL = (
    "add", "update_content", "deactivate", "supersede", "confirm", "unsure",
    "shelve", "revive", "update_meta", "by_id", "search", "similar", "profiles",
    "recent", "stale", "top_intentions", "shelved_intentions", "trends", "chain",
    "mark_recalled", "agent_remember", "agent_recall", "agent_trends",
    "agent_forget", "extract_from_conversation", "reflect",
)

# 调用方会显式传的关键参数(qv 是本地引擎的内部优化, 语义层不吃)
CRITICAL_PARAMS = {
    "add": ("kind", "source_message_id", "embedding", "importance"),
    "search": ("k", "include_expired"),
    "similar": ("k",),
    "recent": ("limit", "kind", "include_expired", "status"),
    "stale": ("limit", "kind"),
    "top_intentions": ("limit", "min_mentions"),
    "shelved_intentions": ("limit",),
    "trends": ("days", "limit"),
    "agent_recall": ("limit", "include_history"),
    "agent_trends": ("days", "limit"),
    "update_content": ("embedding", "set_status"),
    "supersede": ("kind", "importance", "embedding", "confidence", "source_message_id"),
}


def test_both_backends_expose_the_same_protocol():
    for name in PROTOCOL:
        assert callable(getattr(MemoryEngine, name, None)), f"本地引擎缺 {name}"
        assert callable(getattr(Mem0Backend, name, None)), (
            f"Mem0Backend 缺 {name}: 切到 mem0 后端后该入口会 AttributeError")


def test_mem0_signatures_accept_what_callers_pass():
    for name, params in CRITICAL_PARAMS.items():
        mem = inspect.signature(getattr(Mem0Backend, name)).parameters
        eng = inspect.signature(getattr(MemoryEngine, name)).parameters
        for p in params:
            assert p in mem, f"Mem0Backend.{name}() 不接受 {p}="
            assert p in eng, f"MemoryEngine.{name}() 不接受 {p}="


class TestMem0ServesAuditCalls:
    """记忆审计页那套调用(by_id / search(include_expired))要在 mem0 后端上真跑得通."""

    async def test_by_id_and_history_search_work(self, env):
        backend, _fake, _db = env
        await backend.local.add("用户喜欢猫", "fact", importance=7)
        rows = await backend.recent(limit=10, kind="fact", include_expired=False, status=None)
        assert len(rows) == 1
        assert await backend.by_id(rows[0].id) is not None
        hits = await backend.search("猫", k=5, include_expired=True)
        assert hits and hits[0][0].content == "用户喜欢猫"

    async def test_intention_lifecycle_helpers_delegate(self, env):
        backend, _fake, _db = env
        mid = await backend.local.add("想学贝斯", "intention", importance=6)
        assert (await backend.shelve(mid))["ok"] is True
        assert (await backend.revive(mid))["ok"] is True
        assert [m.id for m in await backend.top_intentions(limit=5, min_mentions=1)] == [mid]
        assert await backend.chain(mid)


class TestReflectAndForget:
    async def test_reflect_merge_without_content_skips_whole_op(self, env):
        """与本地引擎同规: LLM 一次格式偏差不能把记忆内容抹成空串(数据丢失级)."""
        backend, fake, db = env
        keep = await backend.add("用户在戒烟", "fact")
        other = await backend.add("用户喜欢徒步", "fact")

        async def fake_complete(messages, **kw):
            return f'[{{"op":"merge","keep_id":"{keep}","drop_ids":["{other}"]}}]'

        backend.gw.complete = fake_complete
        stats = await backend.reflect()
        assert stats["merged"] == 0
        async with db() as s:
            a, b = await s.get(Memory, keep), await s.get(Memory, other)
        # 整单跳过: 内容不被抹空, drop 侧也不被误停用
        assert a.active and "戒烟" in a.content
        assert b.active and "徒步" in b.content

    async def test_reflect_merge_with_content_applies(self, env):
        backend, fake, db = env
        keep = await backend.add("用户在戒烟", "fact")
        drop = await backend.add("用户想戒糖", "fact")

        async def fake_complete(messages, **kw):
            return (f'[{{"op":"merge","keep_id":"{keep}","drop_ids":["{drop}"],'
                    f'"content":"用户在戒口欲(烟和糖)"}}]')

        backend.gw.complete = fake_complete
        stats = await backend.reflect()
        assert stats["merged"] == 1
        async with db() as s:
            a, b = await s.get(Memory, keep), await s.get(Memory, drop)
        assert "戒口欲" in a.content
        assert not b.active

    async def test_agent_forget_shadow_hits_semantic_layer(self, env):
        """mem0 命中但目录缺行(迁移前老记忆)时, 必须真删语义层而不是假报成功."""
        backend, fake, db = env
        mid = _mid()
        fake.search_results = [{"id": mid, "memory": "迁移前的老记忆", "score": 0.9}]
        r = await backend.agent_forget("老记忆")
        assert r["ok"] is True
        assert fake.deleted == [mid], "影子记忆必须走 mem0.delete, 否则下次照样被召回"


class TestCatalogStaysVectorless:
    """目录账本按设计不存向量(语义层在 qdrant): local 引擎的缺失回填(T58)不能波及它,
    否则 mem0 模式每条记忆要打两次 embedding, 回退检索的口径也跟着变."""

    async def test_vectorless_catalog_rows_are_not_backfilled(self, env):
        backend, _fake, _db = env
        backend.cfg.embedding.enabled = True
        backend.cfg.embedding.model = "emb-a"
        await backend.add("用户喜欢周末徒步", "profile")
        assert await backend.embedding_mismatch() == 0
        assert await backend.local.reembed_mismatched() == 0
        assert backend.gw.embed_calls == 0, "mem0 模式不为目录层打 embedding"


class TestEmbeddingMarker:
    """qdrant 集合的 embedding 模型指纹: 换模型后必须喊出来, 不能静默失真."""

    def test_first_write_no_warning(self, tmp_path, caplog):
        from echo.memory.mem0_backend import _write_embedding_marker
        with caplog.at_level("WARNING", logger="echo.memory.mem0"):
            _write_embedding_marker(tmp_path / "qdrant", "emb-a")
        assert not caplog.records
        assert (tmp_path / "qdrant" / ".embedding_model").read_text(encoding="utf-8") == "emb-a"

    def test_model_change_warns_loudly(self, tmp_path, caplog):
        from echo.memory.mem0_backend import _write_embedding_marker
        _write_embedding_marker(tmp_path / "qdrant", "emb-a")
        with caplog.at_level("WARNING", logger="echo.memory.mem0"):
            _write_embedding_marker(tmp_path / "qdrant", "emb-b")
        assert any("qdrant" in r.message and "重建" in r.message for r in caplog.records)
        # 指纹更新为新模型: 下次重启不再重复告警
        assert (tmp_path / "qdrant" / ".embedding_model").read_text(encoding="utf-8") == "emb-b"

    def test_runtime_model_swap_warns(self, env, caplog):
        backend, _fake, _db = env
        backend._built_emb_model = "old-emb"   # 生产中 build 必有模型(工厂 gating embedding_ready)
        backend.cfg.embedding.model = "other-emb"
        with caplog.at_level("WARNING", logger="echo.memory.mem0"):
            backend.start_embedding_maintenance()
        assert any("运行中" in r.message and "qdrant" in r.message
                   for r in caplog.records)
