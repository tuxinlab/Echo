"""mem0 后端测试: 事件同步/检索重排/自编辑工具/工厂切换(全程不触网)."""
import uuid

import pytest
from sqlalchemy import select

from conftest import FakeGateway, make_test_cfg
from echo.db import Memory
from echo.memory import create_memory_backend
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
