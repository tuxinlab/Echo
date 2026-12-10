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
    assert "[m:" in sys and mid[:8] in sys  # 引用标记(T38): 8 位短 id 随行
    assert "如果不对请纠正我" in sys  # 措辞分级提示只在有未确认条目时出现
    await eng.confirm(mid)
    sys2 = await cb.build_system("sess-none", "徒步")
    assert "] 用户喜欢徒步" in sys2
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
    刚记下的事(或捞回已忘掉的事), 所以逐个动作锁行为。
    增量维护在缓存「已加载」后才生效 —— 载入前的写入走整表重载路径, 由
    test_fresh_engine_reloads_before_first_search 单独锁。"""
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    emb = await eng._emb("向量")
    await eng._vectors()  # 预热: 标记「已加载」, 此后的写入走增量维护

    a = await eng.add("用户偏爱暗色界面", "fact", embedding=emb)
    assert [mid for mid, _m, _v in eng._cache] == [a], "add 后缓存应含且仅含新条目"

    b = await eng.add("用户在学吉他", "fact", embedding=emb)
    assert {mid for mid, _m, _v in eng._cache} == {a, b}

    c = await eng.supersede(a, "用户改用浅色界面", embedding=emb)
    assert {mid for mid, _m, _v in eng._cache} == {b, c}, "取代后旧条目让位新条目"

    await eng.deactivate(b)
    assert [mid for mid, _m, _v in eng._cache] == [c], "停用后从缓存摘除"

    emb2 = await eng._emb("浅色界面")
    await eng.update_content(c, "用户改用浅色界面了", embedding=emb2)
    assert {mid for mid, _m, _v in eng._cache} == {c}
    cached_vec = {mid: v for mid, _m, v in eng._cache}[c]
    assert cached_vec.tobytes() == emb2.tobytes(), "update_content 要原地换上新向量"

    # 无 embedding 的写入不进缓存(本来就检索不到)
    d = await eng.add("没有向量的记忆", "fact")
    assert d not in {mid for mid, _m, _v in eng._cache}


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


# ---- T37 混合检索: 向量+FTS 融合 -----------------------------------------

async def test_hybrid_fusion_recovers_keyword_hits(tmp_path, db):
    """关键词独占命中(向量零分/无向量)经融合进入结果, 不再被余弦阈值一票否决。

    A 无向量(写入时 embedding 失败的真实场景), 只有关键词"玄寰"能找到它;
    B 有向量且与查询向量自相似=1.0。融合后 B 靠双榜加分排前, A 靠 FTS 名次折算相关度入围。
    """
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    await eng.add("玄寰是用户的项目代号", "fact")          # 无向量 → 只能走关键词
    b = await eng.add("今天天气真不错", "fact",
                      embedding=await eng._emb("今天天气真不错"))
    qv = await eng._emb("今天天气真不错")
    hits = await eng.search("聊聊玄寰 今天天气真不错", qv=qv)
    by_id = {m.id: (m, sc) for m, sc in hits}
    assert b in by_id and by_id[b][1] > 0.8
    assert len(hits) == 2, "关键词独占命中的 A 也要进结果(融合, 不是向量独大)"
    assert hits[0][0].id == b


async def test_search_threshold_configurable(tmp_path, db):
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    text = "用户在研究量子计算"
    await eng.add(text, "fact", embedding=await eng._emb(text))
    qv = await eng._emb(text)
    cfg.memory.vector_threshold = 0.99   # 抬高命中线 → 向量零命中 → FTS 顶上, 不空手
    hits = await eng.search(text, qv=qv)
    assert len(hits) == 1 and hits[0][1] < 1.0  # FTS 路径的分数口径, 不是余弦


# ---- T39 向量指纹: 换 embedding 模型检测 + 重嵌 --------------------------

async def test_embedding_fingerprint_mismatch_and_reembed(tmp_path, db):
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    mid = await eng.add("用户养了一只橘猫", "fact",
                        embedding=await eng._emb("用户养了一只橘猫"))
    assert await eng.embedding_mismatch() == 0
    cfg.embedding.model = "better-emb"  # 用户换了 embedding 模型
    assert await eng.embedding_mismatch() == 1
    ids, mat = await eng._vectors()
    assert ids == [] and mat.size == 0, "指纹不符的向量不进缓存(另一个语义空间, 维度相同也不可比)"
    assert await eng.reembed_mismatched() == 1
    assert await eng.embedding_mismatch() == 0
    row = await eng.by_id(mid)
    assert row.embedding_model == "better-emb"
    qv = await eng._emb("用户养了一只橘猫")
    hits = await eng.search("用户养了一只橘猫", qv=qv)
    assert len(hits) == 1 and hits[0][0].id == mid  # 重嵌后回到向量检索(自相似=1)


# ---- T58 向量缺失自动回填: 中途才配置 embedding 的用户, 历史记忆不再永远缺席语义召回 ----

class _FlakyGateway(FakeGateway):
    """embedding 端点故障替身: fail=True 时整批返回 None(真网关失败时的同一约定)."""
    fail_embed = False

    async def embed(self, texts):
        if self.fail_embed:
            return None
        return await super().embed(texts)


class _NoBlankGateway(FakeGateway):
    """拒绝空输入的 embedding 端点替身: 批次里混进空白内容就整批失败."""

    async def embed(self, texts):
        if any(not t.strip() for t in texts):
            return None
        return await super().embed(texts)


async def test_backfill_gives_vectorless_memories_vectors(tmp_path, db):
    """关键词时期写入的记忆没有向量; 配好 embedding 后, 巡检要补齐而不是永远只走 FTS."""
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=False))  # 起初没配向量
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    a = await eng.add("用户养了一只橘猫", "fact")  # 写入时 embedding 未就绪 → 没有向量
    b = await eng.add("用户在学钢琴", "fact")
    cfg.embedding.enabled, cfg.embedding.model = True, "fake-emb"  # 用户后来配好了
    assert await eng.embedding_mismatch() == 2
    assert await eng.reembed_mismatched() == 2
    assert await eng.embedding_mismatch() == 0
    for mid in (a, b):
        row = await eng.by_id(mid)
        assert row.embedding is not None and row.embedding_model == "fake-emb"
    # 关键词路命中不了的查询, 只有向量路能找到 → 补齐的记忆回到了语义召回
    hits = await eng.search("明天会下雨吗", qv=await gw.embed_one("用户养了一只橘猫"))
    assert a in {m.id for m, _ in hits}
    calls = gw.embed_calls
    assert await eng.reembed_mismatched() == 0  # 幂等: 没有待补的就不白打 embedding
    assert gw.embed_calls == calls


async def test_backfill_leaves_expired_and_forgotten_memories_alone(tmp_path, db):
    """回填范围与向量缓存同规: 只管现行有效(active 且 valid_until 为空)的记忆."""
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    eng = MemoryEngine(cfg, FakeGateway(cfg), db)
    current = await eng.add("用户在学钢琴", "fact")
    old = await eng.add("用户住在上海", "fact")
    newer = await eng.supersede(old, "用户搬到了杭州")  # 旧行关 valid_until 留档(ADR-010)
    gone = await eng.add("用户养了一只橘猫", "fact")
    await eng.deactivate(gone)
    assert await eng.embedding_mismatch() == 2  # current + newer; old / gone 不在队列里
    assert await eng.reembed_mismatched() == 2
    assert (await eng.by_id(old)).embedding is None
    assert (await eng.by_id(gone)).embedding is None
    assert (await eng.by_id(newer)).embedding is not None
    assert (await eng.by_id(current)).embedding is not None


async def test_backfill_skips_blank_memory_so_it_cannot_block_the_queue(tmp_path, db):
    """remember 工具不校验空内容: 空白记忆没有语义可补; 若端点拒绝空输入(替身模拟的
    行为, 真端点未必), 混进批次还会连带整批补不上 —— 所以直接不进队列."""
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    gw = _NoBlankGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    await eng.add("   ", "fact")  # 空白记忆: 没有语义可补
    real = await eng.add("用户在学钢琴", "fact")
    assert await eng.embedding_mismatch() == 1  # 空白的不计入 → 巡检不会永远报"未完成"
    assert await eng.reembed_mismatched() == 1
    assert (await eng.by_id(real)).embedding is not None


async def test_backfill_stops_cleanly_when_endpoint_fails_then_resumes(tmp_path, db):
    """端点不可用(如 Ollama 还没起来): 不抛异常、不写半截向量; 下次启动续跑补齐."""
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    gw = _FlakyGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    a = await eng.add("用户在学钢琴", "fact")
    gw.fail_embed = True
    assert await eng.reembed_mismatched() == 0
    assert (await eng.by_id(a)).embedding is None
    assert await eng.embedding_mismatch() == 1  # 账仍挂着, 下次启动接着补
    gw.fail_embed = False
    assert await eng.reembed_mismatched() == 1
    assert (await eng.by_id(a)).embedding is not None


async def test_backfill_preserves_updated_at(tmp_path, db):
    """补向量是维护不是活跃度: updated_at 必须钉住原值 —— stale()/trends()/时近性
    半衰期都拿它当「最近活跃」, 刷成现在会把旧记忆伪装成新话题."""
    import datetime as dt

    from sqlalchemy import update as sa_update

    from echo.config import EmbedCfg
    from echo.db import Memory
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    eng = MemoryEngine(cfg, FakeGateway(cfg), db)
    mid = await eng.add("用户在学钢琴", "fact")
    old = dt.datetime.now() - dt.timedelta(days=60)
    async with db() as s, s.begin():
        await s.execute(sa_update(Memory).where(Memory.id == mid).values(updated_at=old))
    assert await eng.reembed_mismatched() == 1
    row = await eng.by_id(mid)
    assert row.embedding is not None
    assert abs((row.updated_at - old).total_seconds()) < 2, "updated_at 被刷成了现在"


async def test_backfill_does_not_clobber_concurrent_content_update(tmp_path, db):
    """批次等 embedding 期间内容被并发更新: 回填不得拿旧内容的向量盖掉新内容."""
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    mid = await eng.add("用户在学钢琴", "fact")  # 无向量 → 进回填队列
    v_new = await eng._emb("用户改学大提琴了")
    base_embed = gw.embed

    async def embed_with_race(texts):
        await eng.update_content(mid, "用户改学大提琴了", embedding=v_new)  # 并发更新(带新向量)
        return await base_embed(texts)  # 返回的却是旧内容(学钢琴)的向量

    gw.embed = embed_with_race
    assert await eng.reembed_mismatched() == 0  # 条件写(content 已变)不命中 → 不虚报
    row = await eng.by_id(mid)
    assert row.content == "用户改学大提琴了"
    assert row.embedding == v_new.tobytes(), "旧内容的向量盖掉了并发写入的新向量"


async def test_backfill_stops_when_endpoint_returns_wrong_count(tmp_path, db):
    """端点返回条数与输入不符(缺条目): 必须告警停机 —— 按位 zip 会错配, fixed 会虚报,
    返回空清单时同一批还会被无限重选."""
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    a = await eng.add("用户养了一只橘猫", "fact")
    b = await eng.add("用户在学钢琴", "fact")
    base_embed = gw.embed

    async def short_embed(texts):
        return (await base_embed(texts))[:1]  # 两行只回一条

    gw.embed = short_embed
    assert await eng.reembed_mismatched() == 0
    for mid in (a, b):
        assert (await eng.by_id(mid)).embedding is None  # 一条都不写(不错配)


async def test_backfill_reloads_cache_despite_concurrent_write(tmp_path, db):
    """回填 bump() 清缓存后, 并发写入不能把缓存变成只剩自己的残缺索引;
    bump 本身也必须真作废缓存 —— 两种变异都会让补齐后的记忆从向量路消失."""
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    eng = MemoryEngine(cfg, FakeGateway(cfg), db)
    a = await eng.add("用户养了一只橘猫", "fact", embedding=await eng._emb("用户养了一只橘猫"))
    await eng.search("一句与任何记忆无字面相交的话",
                     qv=await eng._emb("用户养了一只橘猫"))  # 预热: 缓存装入 A
    b = await eng.add("用户在学钢琴", "fact")  # 关键词时期: 无向量
    assert await eng.reembed_mismatched() == 1  # 补齐 B, 触发 bump
    await eng.add("用户周末喜欢徒步", "fact",
                  embedding=await eng._emb("用户周末喜欢徒步"))  # bump 后并发写(增量维护应被禁用)
    hits_b = await eng.search("另一句无关的话", qv=await eng._emb("用户在学钢琴"))
    assert b in {m.id for m, _ in hits_b}, "补齐后的 B 必须能被向量路召回"
    hits_a = await eng.search("第三句无关的话", qv=await eng._emb("用户养了一只橘猫"))
    assert a in {m.id for m, _ in hits_a}, "原有的 A 不能从索引里消失"


async def test_cache_reloads_after_bump_and_keeps_maintaining(tmp_path, db):
    """缓存「已加载」标记必须在全量重载后复位: 否则第一次 bump 之后本进程的增量维护
    永久失效 —— 新写记忆进不了向量索引、被取代的旧记忆继续被当现行召回(这条回归真的发生过)."""
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    eng = MemoryEngine(cfg, FakeGateway(cfg), db)
    await eng.add("用户养了一只橘猫", "fact")      # 无向量 → 进回填队列
    assert await eng.reembed_mismatched() == 1     # 补齐并触发 bump(与启动巡检同一出口)
    b = await eng.add("用户在学钢琴", "fact",
                      embedding=await eng._emb("用户在学钢琴"))  # bump 之后的增量写入
    hits_b = await eng.search("一句与记忆无字面相交的话", qv=await eng._emb("用户在学钢琴"))
    assert b in {m.id for m, _ in hits_b}, "bump 重载后新写的记忆必须能被向量路召回"
    c = await eng.add("用户周末喜欢徒步", "fact")
    c2 = await eng.supersede(c, "用户周末改去攀岩",
                             embedding=await eng._emb("用户周末改去攀岩"))
    hits = await eng.search("再一句无关的话", qv=await eng._emb("用户周末改去攀岩"))
    ids = {m.id for m, _ in hits}
    assert c2 in ids and c not in ids, "取代后旧行不应再以现行身份被召回"


async def test_fresh_engine_reloads_before_first_search(tmp_path, db):
    """进程启动时缓存同样「未加载」: 重启后首次写入若先于首次检索(链接摄取/MCP 记忆都是
    这个顺序), 半个索引不能被当成完整索引 —— 库里既有的向量行不能丢(这条回归真的发生过)."""
    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    gw = FakeGateway(cfg)
    old = MemoryEngine(cfg, gw, db)  # 上一个进程: 写入两条带向量记忆
    await old.add("用户养了一只橘猫", "fact", embedding=await old._emb("用户养了一只橘猫"))
    await old.add("用户在学钢琴", "fact", embedding=await old._emb("用户在学钢琴"))
    fresh = MemoryEngine(cfg, gw, db)  # 模拟重启: 全新引擎, 共享同一库
    await fresh.add("用户周末喜欢徒步", "fact",
                    embedding=await fresh._emb("用户周末喜欢徒步"))  # 先写后查
    hits = await fresh.search("一句与记忆无字面相交的话",
                              qv=await fresh._emb("用户养了一只橘猫"))
    assert hits, "至少不该空手"
    assert any(m.content == "用户养了一只橘猫" for m, _ in hits), \
        "重启后库里既有的向量行必须能被召回(不能只剩重启后写入的那条)"


async def test_by_ref_prefix_resolution(engine_):
    eng, _ = engine_
    mid = await eng.add("用户喜欢周末徒步", "profile")
    assert (await eng.by_ref(mid)).id == mid          # 完整 id
    assert (await eng.by_ref(mid[:8])).id == mid      # 8 位短前缀(对话内徽章)
    assert await eng.by_ref("zzzzzzzz") is None
    assert await eng.by_ref("") is None


# ---- T36 使用信号: 复述增益 / 休眠失活 ------------------------------------

def test_usage_rehearsal_and_dormancy():
    import datetime as dt

    from echo.db import Memory, now
    from echo.memory import scoring
    fresh = Memory(content="x", importance=5, status="confirmed", recall_count=8,
                   last_recalled_at=now())
    assert scoring.usage(fresh) > 1.0                    # 近期被召回: 复述微升
    stale = Memory(content="x", importance=5, status="confirmed", recall_count=99,
                   last_recalled_at=now() - dt.timedelta(days=30))
    assert scoring.usage(stale) == 1.0                   # 30 天没被召回: 增益失效
    dormant = Memory(content="x", importance=2, created_at=now() - dt.timedelta(days=90))
    assert scoring.usage(dormant) < 1.0                  # 从未召回的低重要琐事: 轻微失活
    active = Memory(content="x", importance=8, created_at=now() - dt.timedelta(days=90))
    assert scoring.usage(active) == 1.0                  # 重要记忆不失活


# ---- T36 反馈闭环: 注入去重 / 查询改写 ------------------------------------

async def test_injection_session_dedup(engine_, db):
    """近两轮注入过的相关记忆不再重复注入; 换会话不受影响, 隔轮自然回归。"""
    eng, _ = engine_
    from echo.agent.context import ContextBuilder
    cb = ContextBuilder(eng.cfg, eng, db)
    await eng.add("用户喜欢周末徒步", "profile")
    await eng.add("用户报了周末的徒步团", "fact")
    await eng.add("徒步团的领队很风趣", "fact")
    s1 = await cb.build_system("s", "周末徒步团怎么样")
    assert "用户报了周末的徒步团" in s1 and "徒步团的领队很风趣" in s1
    s2 = await cb.build_system("s", "周末徒步团怎么样")
    assert "用户报了周末的徒步团" not in s2, "刚注入过的不再复读(内容还在历史窗口)"
    assert "徒步团的领队很风趣" not in s2
    s3 = await cb.build_system("s2", "周末徒步团怎么样")
    assert "用户报了周末的徒步团" in s3, "换会话不受影响"


async def test_query_rewrite_rescues_zero_hit_query(engine_, db):
    """原话零命中(关键词不相交) → utility 档改写成关键词补搜, 不再空手。"""
    eng, gw = engine_
    from echo.agent.context import ContextBuilder
    cb = ContextBuilder(eng.cfg, eng, db, gateway=gw)
    eng.cfg.memory.query_rewrite = True
    gw.rewrite_reply = "橘猫"
    await eng.add("用户养了一只橘猫", "fact")
    # 原话与记忆无任何 bigram 相交 → 检索零命中 → 改写触发
    sys = await cb.build_system("s", "那只小动物最近还好吗")
    assert "用户养了一只橘猫" in sys
    assert cb._injected["s"], "补召回的记忆被记录为已注入"


async def test_query_rewrite_disabled_or_no_gateway(engine_, db):
    eng, gw = engine_
    from echo.agent.context import ContextBuilder
    cb = ContextBuilder(eng.cfg, eng, db, gateway=gw)
    eng.cfg.memory.query_rewrite = False
    await eng.add("用户养了一只橘猫", "fact")
    sys = await cb.build_system("s", "那只小动物最近还好吗")
    assert "用户养了一只橘猫" not in sys
    cb2 = ContextBuilder(eng.cfg, eng, db, gateway=None)  # 网关缺位: 跳过改写
    eng.cfg.memory.query_rewrite = True
    sys2 = await cb2.build_system("s", "那只小动物最近还好吗")
    assert "用户养了一只橘猫" not in sys2


# ---- T36 reflect: 轮转复审 + 矛盾扫描 ------------------------------------

async def test_reflect_review_rotation(engine_):
    """复审标记落在 listing 全员上; 轮转保证下一批最久未复审的优先入场。"""
    eng, gw = engine_
    ids = [await eng.add(f"记忆第{i}条内容", "fact") for i in range(30)]
    stats = await eng.reflect()
    assert stats["conflicts"] == 0
    reviewed = 0
    for mid in ids:
        m = await eng.by_id(mid)
        if m.last_reviewed_at is not None:
            reviewed += 1
    assert reviewed == 30, "review_set = 最新25 + 最久未复审25, 30 条应全部被覆盖"


async def test_reflect_conflict_sweep_supersedes(tmp_path, db):
    """向量相近但说法冲突的对子交 LLM 裁决 → supersede, 旧版关有效期留档。"""
    import numpy as np

    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    v = np.zeros(8, dtype=np.float32)
    v[0] = 1.0
    v2 = v.copy()
    v2[0] = 0.9
    v2[1] = float(np.sqrt(1 - 0.81))  # 与 v 余弦 0.9 ≥ 0.62, 判定为"疑似同一事实"
    a = await eng.add("用户住在北京", "fact", embedding=v)
    b = await eng.add("用户住在上海", "fact", embedding=v2)
    gw.conflict_reply = (f'[{{"old_id":"{a}","new_id":"{b}",'
                         f'"content":"用户现居上海"}}]')
    stats = await eng.reflect()
    assert stats["conflicts"] == 1
    old = await eng.by_id(a)
    assert old.valid_until is not None and old.status == "corrected"  # ADR-010 留档
    rows = await eng.recent()
    assert len(rows) == 2  # b 保留 + 裁决新行; a 退出现行
    new = [r for r in rows if r.id not in (a, b)][0]
    assert new.content == "用户现居上海" and new.supersedes_id == a


async def test_reflect_conflict_verdict_outside_pair_is_ignored(tmp_path, db):
    """裁决引用的 id 不在送裁对子里 → 拒绝执行(与 reflect listed_ids 同一道防线)。"""
    import numpy as np

    from echo.config import EmbedCfg
    cfg = make_test_cfg(tmp_path, embedding=EmbedCfg(enabled=True, model="fake-emb"))
    gw = FakeGateway(cfg)
    eng = MemoryEngine(cfg, gw, db)
    v = np.zeros(8, dtype=np.float32)
    v[0] = 1.0
    v2 = v.copy()
    v2[0] = 0.9
    v2[1] = float(np.sqrt(1 - 0.81))
    a = await eng.add("用户住在北京", "fact", embedding=v)
    b = await eng.add("用户住在上海", "fact", embedding=v2)
    gw.conflict_reply = ('[{"old_id":"0123456789abcdef0123456789abcdef",'
                         '"new_id":"' + b + '","content":"用户现居火星"}]')
    stats = await eng.reflect()
    assert stats["conflicts"] == 0
    assert (await eng.by_id(a)).valid_until is None  # 编外 id 不动手


# ---- T40 注入预算 ---------------------------------------------------------

async def test_injection_budget_prefers_importance_and_rel(engine_, db, monkeypatch):
    """预算内: 相关记忆必保, 画像按重要度降序填剩余; 低重要度画像被挤出。

    本测专测预算, 关掉同主题去重(模板化夹具文案相似度天然过高, 会被 T33 收敛成一条),
    并用"低重要度组全部缺席 + 高重要度组至少一条在场"做断言 ——
    高重要度内部同分时序不保证具体谁入围(同秒写入), 但 15 条高分组(≈315字)
    必然撑爆 269 字的剩余预算, 低分组一定轮不到。
    """
    import echo.agent.context as ctx
    from echo.agent.context import ContextBuilder
    eng, _ = engine_
    cb = ContextBuilder(eng.cfg, eng, db)
    topics = ["摄影", "烹饪", "骑行", "书法", "观鸟", "陶艺", "潜水", "木工", "天文", "烘焙",
              "围棋", "水彩", "长跑", "鼓乐", "皮艇", "攀岩", "养多肉", "编绳", "茶道", "剪辑",
              "养蜂", "粤剧", "剑道", "魔方", "航模", "刺绣", "滑板", "桥牌", "篆刻", "瑜伽"]
    for i, t in enumerate(topics):
        await eng.add(f"用户长期坚持的爱好是{t}", "profile",
                      importance=1 if i < 15 else 9)
    await eng.add("用户本周六要去爬山", "fact")
    monkeypatch.setattr(ctx, "_MEMORY_BUDGET_CHARS", 300)
    monkeypatch.setattr(ctx, "_SAME_TOPIC_RATIO", 1.1)  # 关掉同主题去重
    sys = await cb.build_system("s", "爬山")
    assert "用户本周六要去爬山" in sys, "相关记忆优先保, 不被画像挤掉"
    assert any(f"爱好是{t}" in sys for t in topics[15:]), "高重要度画像入围"
    assert all(f"爱好是{t}" not in sys for t in topics[:15]), "低重要度画像全部被预算挤出"


# ---- T42 时间语义检索 ------------------------------------------------------

def test_parse_time_hint_windows():
    import datetime as dt

    from echo.memory.timeparse import parse_time_hint
    n = dt.datetime(2026, 11, 13, 15, 30)
    s, e = parse_time_hint("上周说的那个民宿", n)
    assert s.weekday() == 0 and (e - s).days == 7 and e <= n  # 上周: 周一起的 7 天窗
    s2, e2 = parse_time_hint("上上上周无聊吗", n)  # 长词优先级: 上上周 命中, 不落进 上周
    assert (e2 - s2).days == 7
    s3, e3 = parse_time_hint("上个月在忙什么", n)
    assert (s3.year, s3.month, s3.day) == (2026, 10, 1)
    assert (e3.year, e3.month, e3.day) == (2026, 11, 1)
    s4, e4 = parse_time_hint("去年这个时候", n)
    assert s4 == dt.datetime(2025, 1, 1) and e4 == dt.datetime(2026, 1, 1)
    s5, e5 = parse_time_hint("三天前说的", n)
    assert (e5 - s5) == dt.timedelta(days=3) and s5 < n - dt.timedelta(days=1)
    s6, e6 = parse_time_hint("二十天前", n)
    assert (n - e6).days == 10 and (n - s6).days == 30  # 中文数字 ±50% 模糊窗
    assert parse_time_hint("帮我记一下明天要买牛奶", n) is None  # 无时间词不误触发


async def test_time_hint_boosts_in_window_memory(engine_, db):
    """查询带时间词时, 窗内记忆翻到窗外但更新的记忆前面(occurred_at 首次参与排序)。

    夹具用"三天前"(±50% 模糊窗)而不是"上个月" —— 后者的窗口随今天几号漂移, 跨月跑必翻车。
    """
    import datetime as dt

    from sqlalchemy import update

    from echo.db import Memory, now
    eng, _ = engine_
    a = await eng.add("用户看中的民宿在大理", "fact")
    b = await eng.add("用户看中的民宿在阳朔", "fact")
    async with eng.sm() as s, s.begin():
        past = now() - dt.timedelta(days=3)
        # 三天前 → 窗内。记录时间也一并回填: A 是"三天前说出口后没再被碰过"的记忆,
        # 这样基线(无时间词)里 B 靠时近性稳定排前, 而不是和 A 同秒同分随机排。
        await s.execute(update(Memory).where(Memory.id == a).values(
            occurred_at=past, created_at=past, updated_at=past))
    base = await eng.search("民宿")
    assert [m.id for m, _ in base][0] == b, "无时间词: 更新的 B 靠时近性排前(基线)"
    hinted = await eng.search("三天前说的那个民宿")
    assert [m.id for m, _ in hinted][0] == a, "带时间词: 窗内的 A 翻到最前"
    assert len(hinted) == 2, "窗外记忆只软惩罚不清零"
