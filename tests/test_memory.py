"""记忆引擎测试: 写入/FTS检索/回退/抽取合并管线(假网关)."""
import pytest

from conftest import FakeGateway, make_test_cfg
from echo.memory import MemoryEngine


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


# ---- T30 双时态: 取代/历史召回/召回追踪/趋势 ------------------------------

async def test_supersede_retires_old_keeps_history(engine_):
    eng, _ = engine_
    old_id = await eng.add("用户喜欢晚上工作", "profile")
    new_id = await eng.supersede(old_id, "用户不再喜欢晚上工作")
    assert new_id
    # 常规召回只剩新记忆(旧记忆退出; 新记忆本来也命中同一检索词)
    assert [m.id for m, _ in await eng.search("晚上工作")] == [new_id]
    assert [m.id for m in await eng.recent()] == [new_id]
    # 但历史里还在, 且时间区间正确
    rows = await eng.recent(include_expired=True)
    by = {m.id: m for m in rows}
    assert len(rows) == 2
    assert by[old_id].valid_until is not None and by[old_id].active
    assert by[new_id].valid_from is not None
    assert by[new_id].supersedes_id == old_id
    # 常规画像注入不再带旧偏好
    assert [m.id for m in await eng.profiles()] == [new_id]


async def test_merge_supersede_action_creates_history(engine_):
    eng, gw = engine_
    gw.extract_reply = '[{"content":"用户想学Rust","kind":"intention"}]'
    gw.merge_reply = '{"action":"add"}'
    await eng.extract_from_conversation([{"role": "user", "content": "我想学Rust"}])
    old_id = (await eng.recent())[0].id
    # 之后用户说不想学了 → 合并器裁决 supersede
    gw.extract_reply = '[{"content":"用户不想学Rust了","kind":"intention"}]'
    gw.merge_reply = f'{{"action":"supersede","target_id":"{old_id}","content":"用户不想学Rust了"}}'
    await eng.extract_from_conversation([{"role": "user", "content": "我其实不想学Rust了"}])
    rows = await eng.recent(include_expired=True)
    assert len(rows) == 2
    new = [m for m in rows if m.id != old_id][0]
    assert new.supersedes_id == old_id
    assert [m.id for m in await eng.recent()] == [new.id]


async def test_supersede_missing_old_returns_none(engine_):
    eng, _ = engine_
    assert await eng.supersede("nonexistent", "x") is None
    mid = await eng.add("旧记忆", "fact")
    await eng.deactivate(mid)
    assert await eng.supersede(mid, "x") is None  # 已停用不再取代


async def test_chain_walks_supersede_timeline(engine_):
    eng, _ = engine_
    v1 = await eng.add("用户想做第二大脑", "intention")
    v2 = await eng.supersede(v1, "用户在做第二大脑")
    v3 = await eng.supersede(v2, "用户的第二大脑已上线")
    members = await eng.chain(v3)
    assert [m.id for m in members] == [v1, v2, v3]
    assert [m.content for m in members][0] == "用户想做第二大脑"


async def test_agent_recall_include_history(engine_):
    eng, _ = engine_
    old_id = await eng.add("用户喜欢晚上工作", "profile")
    await eng.supersede(old_id, "用户不再喜欢晚上工作")
    # 默认: 只回现行有效
    now_res = await eng.agent_recall("晚上工作")
    assert [m["content"] for m in now_res["memories"]] == ["用户不再喜欢晚上工作"]
    assert now_res["memories"][0]["history"] == []
    # 带历史: 旧版本连同生效区间一起返回
    hist = await eng.agent_recall("晚上工作", include_history=True)
    items = {m["content"]: m for m in hist["memories"]}
    assert "用户喜欢晚上工作" in items
    assert items["用户喜欢晚上工作"]["valid_until"] is not None
    assert items["用户不再喜欢晚上工作"]["history"][0]["content"] == "用户喜欢晚上工作"
    assert "valid_from" in items["用户不再喜欢晚上工作"]


async def test_recall_marks_recalled(engine_):
    eng, _ = engine_
    mid = await eng.add("用户养了橘猫", "fact")
    await eng.agent_recall("橘猫")
    m = await eng.by_id(mid)
    assert m.recall_count == 1 and m.last_recalled_at is not None
    await eng.agent_recall("橘猫")
    assert (await eng.by_id(mid)).recall_count == 2


async def test_confirm_bumps_confidence(engine_):
    eng, _ = engine_
    mid = await eng.add("用户在杭州", "fact", confidence=0.8)
    await eng.confirm(mid)
    m = await eng.by_id(mid)
    assert m.last_confirmed_at is not None
    assert m.confidence == pytest.approx(0.9)


async def test_trends_window_and_kinds(engine_):
    eng, _ = engine_
    await eng.add("用户在做Echo项目", "fact")
    await eng.add("用户想学Rust", "intention")
    await eng.add("用户喜欢安静", "profile")
    await eng.add("用户上周的截图素材", "episode")
    topics = await eng.trends(days=30)
    kinds = {m.kind for m in topics}
    assert kinds == {"fact", "intention"}
    assert len(topics) == 2
    out = await eng.agent_trends(days=30)
    assert out["ok"] and len(out["topics"]) == 2
    assert {t["kind"] for t in out["topics"]} == {"fact", "intention"}


async def test_status_machine_confirm_unsure_reject(engine_):
    eng, _ = engine_
    mid = await eng.add("用户可能喜欢咖啡", "fact")
    assert (await eng.by_id(mid)).status == "unconfirmed"
    await eng.unsure(mid)
    m = await eng.by_id(mid)
    assert m.status == "unsure" and m.importance == 3  # 降权保留
    await eng.confirm(mid)
    m = await eng.by_id(mid)
    assert m.status == "confirmed" and m.last_confirmed_at is not None
    await eng.deactivate(mid)
    m = await eng.by_id(mid)
    assert m.status == "rejected" and not m.active  # 行还在, 只是退出召回


async def test_supersede_marks_old_corrected(engine_):
    eng, _ = engine_
    old_id = await eng.add("用户在A公司", "fact")
    new_id = await eng.supersede(old_id, "用户在B公司", source_message_id="msg123")
    old = await eng.by_id(old_id)
    new = await eng.by_id(new_id)
    assert old.status == "corrected"
    assert new.created_by == "extract"
    assert new.source_message_id == "msg123"  # 新来源优先于继承


async def test_extract_carries_source_message_id(engine_):
    eng, gw = engine_
    gw.extract_reply = '[{"content":"用户喜欢徒步","kind":"profile"}]'
    gw.merge_reply = '{"action":"add"}'
    await eng.extract_from_conversation([
        {"role": "user", "content": "我喜欢徒步", "id": "umsg1"},
        {"role": "assistant", "content": "好呀"}])
    m = (await eng.recent())[0]
    assert m.source_message_id == "umsg1"


# ---- T33 可信度贯穿: trust 打分 / 注入标记 / 同主题去重 / 情绪性两次规则 ----

async def test_trust_orders_confirmed_above_unconfirmed(engine_):
    eng, _ = engine_
    a = await eng.add("用户喜欢周末徒步", "fact")
    b = await eng.add("用户喜欢周末徒步", "fact")  # 同文同分, 只差可信度
    await eng.confirm(b)
    hits = await eng.search("徒步")
    assert [m.id for m, _ in hits][0] == b  # 确认过的排前(trust 1.1 vs ~0.98)
    await eng.unsure(a)
    hits2 = await eng.search("徒步")
    assert [m.id for m, _ in hits2] == [b, a]  # 存疑的沉底


async def test_injection_marks_unconfirmed_and_hint(engine_, db):
    eng, _ = engine_
    from echo.agent.context import ContextBuilder
    cb = ContextBuilder(eng.cfg, eng, db)
    mid = await eng.add("用户喜欢徒步", "profile")
    sys = await cb.build_system("sess-none", "徒步")
    assert "（未确认）用户喜欢徒步" in sys
    assert "如果不对请纠正我" in sys  # 措辞分级提示只在有未确认条目时出现
    await eng.confirm(mid)
    sys2 = await cb.build_system("sess-none", "徒步")
    assert "- 用户喜欢徒步" in sys2
    assert "（未确认）" not in sys2 and "如果不对请纠正我" not in sys2


async def test_injection_dedupes_same_topic(engine_, db):
    eng, _ = engine_
    from echo.agent.context import ContextBuilder
    cb = ContextBuilder(eng.cfg, eng, db)
    await eng.add("用户喜欢周末去徒步", "fact")
    await eng.add("用户喜欢周末徒步锻炼", "fact")
    sys = await cb.build_system("sess-none", "周末徒步")
    body = sys.split("【与本次对话相关的记忆】")[-1]
    lines = [ln for ln in body.splitlines() if ln.startswith("- ") and "徒步" in ln]
    assert len(lines) == 1  # 同主题只注入得分最高的一条


async def test_emotional_downgrade_twice_rule(engine_):
    eng, gw = engine_
    gw.extract_reply = '[{"content":"用户喜欢夜跑","kind":"profile"}]'
    gw.merge_reply = '{"action":"add"}'
    await eng.extract_from_conversation([{"role": "user", "content": "我常夜跑"}])
    mid = (await eng.recent())[0].id
    # 第一次情绪性否定 → downgrade: 降权保留, 不取代
    gw.extract_reply = '[{"content":"用户说不想夜跑了","kind":"profile"}]'
    gw.merge_reply = f'{{"action":"downgrade","target_id":"{mid}","content":"用户喜欢夜跑"}}'
    await eng.extract_from_conversation([{"role": "user", "content": "唉 不想夜跑了"}])
    m = await eng.by_id(mid)
    assert m.status == "unsure" and m.valid_until is None  # 仍在召回, 只是降权
    assert len(await eng.recent()) == 1
    # 第二次独立否定(目标已 unsure) → 升级为取代
    gw.merge_reply = f'{{"action":"downgrade","target_id":"{mid}","content":"用户不再夜跑"}}'
    await eng.extract_from_conversation([{"role": "user", "content": "真的不跑了"}])
    rows = await eng.recent(include_expired=True)
    assert len(rows) == 2
    old = await eng.by_id(mid)
    assert old.status == "corrected" and old.valid_until is not None
    new = [r for r in rows if r.id != mid][0]
    assert new.supersedes_id == mid


async def test_injection_label_status_beats_last_confirmed(engine_, db):
    """确认过又被存疑/放下的记忆: 状态优先于 last_confirmed_at, 不能直陈(T33)."""
    eng, _ = engine_
    from echo.agent.context import ContextBuilder
    cb = ContextBuilder(eng.cfg, eng, db)
    mid = await eng.add("用户喜欢黑咖啡", "profile")
    await eng.confirm(mid)   # 先确认: last_confirmed_at 落上
    await eng.unsure(mid)    # 后存疑: 用户最近的动作才是最新事实
    m = await eng.by_id(mid)
    assert m.last_confirmed_at is not None and m.status == "unsure"
    sys = await cb.build_system("sess-none", "黑咖啡")
    assert "（存疑）用户喜欢黑咖啡" in sys
    assert "\n- 用户喜欢黑咖啡" not in sys  # 不因曾确认过就直陈
    # 放下: 退出画像注入(profiles 过滤), 相关检索命中时标（已放下）
    mid2 = await eng.add("用户想学冲浪", "intention")
    await eng.shelve(mid2)
    await eng.shelve(mid2)
    sys2 = await cb.build_system("sess-none", "冲浪")
    assert "（已放下）用户想学冲浪" in sys2


async def test_brief_context_excludes_superseded_and_shelved(engine_, db):
    """简报素材不引用已被取代/已放下的记忆(T33/T34: 不复读用户已修正的旧事实)."""
    eng, gw = engine_
    from echo.services.triggers import _build_context
    old = await eng.add("用户喜欢晚上工作", "profile")
    await eng.supersede(old, "用户改成早上工作")
    intention = await eng.add("用户想学吉他", "intention")
    await eng.shelve(intention)
    await eng.shelve(intention)
    await eng.add("用户在做一个 Echo 项目", "fact")
    ctx = await _build_context(eng.cfg, gw, db)
    assert "用户在做一个 Echo 项目" in ctx
    assert "早上工作" in ctx               # 现行事实仍在
    assert "晚上工作" not in ctx           # 被取代的旧事实不进简报
    assert "用户想学吉他" not in ctx       # 已放下的意图不进简报


async def test_trends_excludes_shelved(engine_):
    eng, _ = engine_
    mid = await eng.add("用户想学油画", "intention")
    await eng.add("用户在做Echo项目", "fact")
    await eng.shelve(mid)
    await eng.shelve(mid)  # 连续两次 → shelved
    topics = {m.content for m in await eng.trends(days=30)}
    assert "用户想学油画" not in topics  # 已放下的不算"在想"(T34)
    out = await eng.agent_trends(days=30)
    assert "用户想学油画" not in {t["content"] for t in out["topics"]}


async def test_history_search_ignores_trust(engine_):
    eng, _ = engine_
    low = await eng.add("用户喜欢徒步", "fact", importance=3)
    await eng.confirm(low)
    high = await eng.add("用户周末徒步爬山", "fact", importance=9)
    await eng.unsure(high)
    # 现行检索: trust 生效——确认过的低重要度仍排前
    normal = [m.id for m, _ in await eng.search("徒步")]
    assert normal[0] == low
    # 历史检索: 不乘 trust, 排序回到主题命中+重要度
    hist = [m.id for m, _ in await eng.search("徒步", include_expired=True)]
    assert hist[0] == high


async def test_vector_cache_tracks_mutations_incrementally(tmp_path, db):
    """向量缓存跟着写操作增量走, 不再整表失效: add 追加 / supersede 换新 /
    deactivate 摘除 / update_content 原地替换。增量写错的最坏后果是召回漏掉
    刚记下的事(或捞回已忘掉的事), 所以逐个动作锁行为。"""
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    emb = await eng._emb("向量")

    a = await eng.add("用户偏爱暗色界面", "fact", embedding=emb)
    assert [mid for mid, _ in eng._cache] == [a], "add 后缓存应含且仅含新条目"

    b = await eng.add("用户在学吉他", "fact", embedding=emb)
    assert {mid for mid, _ in eng._cache} == {a, b}

    c = await eng.supersede(a, "用户改用浅色界面", embedding=emb)
    assert {mid for mid, _ in eng._cache} == {b, c}, "取代后旧条目让位新条目"

    await eng.deactivate(b)
    assert [mid for mid, _ in eng._cache] == [c], "停用后从缓存摘除"

    emb2 = await eng._emb("浅色界面")
    await eng.update_content(c, "用户改用浅色界面了", embedding=emb2)
    assert {mid for mid, _ in eng._cache} == {c}
    cached_vec = dict(eng._cache)[c]
    assert cached_vec.tobytes() == emb2.tobytes(), "update_content 要原地换上新向量"

    # 无 embedding 的写入不进缓存(本来就检索不到)
    d = await eng.add("没有向量的记忆", "fact")
    assert d not in {mid for mid, _ in eng._cache}


async def test_reflect_merge_without_content_keeps_memory(engine_):
    """反思管线的 merge 漏给 content 时必须跳过, 不能把保留记忆清成空串:
    模型一次格式偏差 = 一条真记忆被抹掉(内容和 FTS 双双归零), 数据丢失级。"""
    eng, gw = engine_
    keep = await eng.add("用户对花粉过敏", "fact")
    drop = await eng.add("用户对花过敏", "fact")
    stats = {"merged": 0}

    async def fake_complete(messages, **kw):
        stats["prompt"] = messages[1]["content"]
        # 模型漏给 content 的坏输出
        return (f'[{{"op":"merge","keep_id":"{keep}",'
                f'"drop_ids":["{drop}"]}}]')

    gw.complete = fake_complete
    out = await eng.reflect()
    assert stats["merged"] == 0 and out["merged"] == 0
    m = await eng.by_id(keep)
    assert m.active and m.content == "用户对花粉过敏", "保留记忆的内容不能被清空"
    async with eng.sm() as s:
        from sqlalchemy import select

        from echo.db import Memory
        live = (await s.execute(
            select(Memory).where(Memory.active))).scalars().all()
    assert {x.content for x in live} == {"用户对花粉过敏", "用户对花过敏"}, (
        "content 缺失的 op 要整个跳过: 不清空保留记忆, 也不执行它的 drop_ids —— "
        "半执行一个坏 op 只会把重复记忆悄悄删掉而合并版本没写进去")
