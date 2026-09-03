"""记忆引擎测试: 写入/FTS检索/回退/抽取合并管线(假网关)."""
import pytest
from sqlalchemy import select

from echo.db import Memory
from echo.memory import MemoryEngine

from conftest import FakeGateway, make_test_cfg


@pytest.fixture
def engine_(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    return MemoryEngine(cfg, gw, db), gw


async def test_add_and_fts_search(engine_):
    eng, _ = engine_
    await eng.add("用户喜欢周末徒步", "profile")
    await eng.add("用户在做一个叫 Echo 的项目", "fact")
    hits = await eng.search("徒步")
    assert len(hits) == 1
    assert hits[0][0].content == "用户喜欢周末徒步"
    assert (await eng.search("完全不相关")) == []


async def test_deactivate_excludes(engine_):
    eng, _ = engine_
    mid = await eng.add("用户爱吃辣", "fact")
    assert len(await eng.search("吃辣")) == 1
    await eng.deactivate(mid)
    assert (await eng.search("吃辣")) == []
    assert await eng.recent() == []  # recent 只看 active


async def test_profiles_only_kind(engine_):
    eng, _ = engine_
    await eng.add("用户喜欢安静", "profile")
    await eng.add("用户上周去了杭州", "episode")
    profiles = await eng.profiles()
    assert [m.content for m in profiles] == ["用户喜欢安静"]


async def test_extract_adds_memory(engine_):
    eng, gw = engine_
    gw.extract_reply = '[{"content":"用户喜欢周末徒步","kind":"profile"}]'
    gw.merge_reply = '{"action":"add"}'
    await eng.extract_from_conversation(
        [{"role": "user", "content": "我周末一般去爬山徒步"},
         {"role": "assistant", "content": "听起来很放松"}])
    all_mem = await eng.recent()
    assert [m.content for m in all_mem] == ["用户喜欢周末徒步"]
    assert all_mem[0].kind == "profile"


async def test_extract_merge_none_dedupes(engine_):
    eng, gw = engine_
    gw.extract_reply = '[{"content":"用户喜欢周末徒步","kind":"profile"}]'
    gw.merge_reply = '{"action":"add"}'
    await eng.extract_from_conversation([{"role": "user", "content": "我周末去徒步"}])
    # 第二次同样内容, 合并器裁决 none → 不新增
    gw.merge_reply = '{"action":"none"}'
    await eng.extract_from_conversation([{"role": "user", "content": "我周末去徒步"}])
    assert len(await eng.recent()) == 1


async def test_extract_invalid_json_is_noop(engine_):
    eng, gw = engine_
    gw.extract_reply = "模型胡言乱语不是 JSON"
    await eng.extract_from_conversation([{"role": "user", "content": "内容"}])
    assert await eng.recent() == []


async def test_extract_empty_conversation(engine_):
    eng, _ = engine_
    await eng.extract_from_conversation([])
    assert await eng.recent() == []


async def test_vector_search_with_embedding(tmp_path, db):
    """开 embedding 时同文本向量最相关(确定性 hash 向量, 自身相关度=1).
    综合分 = 0.6*相关度 + 0.25*时近性 + 0.15*重要性, 刚写入→时近性高, 应 >0.9."""
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    await eng.add("用户养了一只橘猫", "fact", embedding=await eng._emb("用户养了一只橘猫"))
    hits = await eng.search("用户养了一只橘猫")
    assert len(hits) == 1 and hits[0][1] > 0.9


async def test_add_writes_fts_and_search_via_fts_join(engine_, db):
    eng, _ = engine_
    await eng.add("北京国际机场接机", "fact")
    hits = await eng.search("机场")
    assert len(hits) == 1
    # 直接查 FTS 表确保索引写入
    from sqlalchemy import text
    async with db() as s:
        n = (await s.execute(text("SELECT count(*) FROM memories_fts"))).scalar()
        assert n == 1
