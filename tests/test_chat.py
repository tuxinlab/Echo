"""ChatService 测试: 上下文不重复 / 工具循环 / 情绪剥离 / 中断兜底落库."""
import asyncio
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from conftest import FakeGateway, make_test_cfg
from echo.db import Message, Session_, Task
from echo.services.chat import ChatService


@pytest.fixture
async def svc(tmp_path, db):
    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    service = ChatService(cfg, gw, MemoryEngineStub(cfg, gw, db), db)
    return service, gw, db


class MemoryEngineStub:
    """chat 流程只用到 profiles/search/抽取入口, 给空实现避免真实管线."""

    def __init__(self, cfg, gw, sm):
        self.cfg, self.gw, self.sm = cfg, gw, sm

    async def profiles(self):
        return []

    async def search(self, query, k=6):
        return []

    async def extract_from_conversation(self, recent):
        return None


async def _collect(gen):
    return [ev async for ev in gen]


async def _make_session(db) -> str:
    async with db() as s, s.begin():
        sess = Session_(title="t")
        s.add(sess)
        await s.flush()
        return sess.id


async def test_user_message_not_duplicated_in_context(svc):
    service, gw, db = svc
    sid = await _make_session(db)
    await _collect(service.stream_chat(sid, "第一句话"))
    await _collect(service.stream_chat(sid, "第二句话"))

    last_msgs = gw.chat_calls[-1]
    user_texts = [m["content"] for m in last_msgs if m["role"] == "user"]
    assert user_texts.count("第二句话") == 1, f"当前用户消息应只出现一次: {user_texts}"
    assert user_texts[:-1] == ["第一句话"], "历史应包含上一轮而非重复当前轮"


async def test_tool_loop_and_text_accumulation(svc):
    service, gw, db = svc
    sid = await _make_session(db)
    gw.script = [
        {"content": "好的，我记一下",
         "tool_calls": [{"id": "c1", "name": "create_task",
                         "args": json.dumps({"title": "周五交报告", "due_at": "2026-09-04"})}]},
        {"content": "已经建好待办啦！[[emotion:happy]]"},
    ]
    events = await _collect(service.stream_chat(sid, "帮我记一下周五要交报告"))

    tool_evs = [e for e in events if e["type"] == "tool"]
    assert len(tool_evs) == 1 and tool_evs[0]["result"]["ok"] is True

    done = [e for e in events if e["type"] == "done"][-1]
    # 中间轮文本不再被末轮覆盖
    assert "好的，我记一下" in done["content"]
    assert "已经建好待办啦" in done["content"]
    assert "[[emotion" not in done["content"]

    emo = [e for e in events if e["type"] == "emotion"][-1]
    assert emo["emotion"] == "happy"

    async with db() as s:
        tasks = (await s.execute(select(Task))).scalars().all()
        assert len(tasks) == 1 and tasks[0].title == "周五交报告"
        assert tasks[0].due_at is not None
        # 工具建的待办要能回链到本轮用户消息(AgentLoop 不能把 message_id 丢掉)
        user_mid = (await s.execute(
            select(Message).where(Message.role == "user"))).scalars().one().id
        assert tasks[0].created_from_message_id == user_mid


async def test_messages_persisted_in_order(svc):
    service, gw, db = svc
    sid = await _make_session(db)
    await _collect(service.stream_chat(sid, "你好"))
    async with db() as s:
        msgs = (await s.execute(
            select(Message).order_by(Message.created_at, Message.id))).scalars().all()
    assert [m.role for m in msgs] == ["user", "assistant"]
    assert msgs[0].created_at < msgs[1].created_at


async def _wait_messages(db, n: int) -> list:
    """兜底落库被派成了脱离取消域的任务, 断言前得等它自己跑完。"""
    msgs: list = []
    for _ in range(200):
        await asyncio.sleep(0.01)
        async with db() as s:
            msgs = list((await s.execute(
                select(Message).order_by(Message.created_at, Message.id))).scalars().all())
        if len(msgs) >= n:
            return msgs
    return msgs


async def test_interrupted_stream_persists_partial(svc):
    service, gw, db = svc
    sid = await _make_session(db)
    gw.script = [{"content": "写到一半的回复"}]
    gw.fail_mid_stream = True

    with pytest.raises(RuntimeError):
        async for _ in service.stream_chat(sid, "讲点什么"):
            pass

    msgs = await _wait_messages(db, 2)
    assert [m.role for m in msgs] == ["user", "assistant"]
    a = msgs[1]
    assert a.content == "写到一半的回复"
    assert a.meta.get("interrupted") is True


def test_disconnect_fallback_does_not_await():
    """按「停止」不是抛异常, 是 ASGI 把整条请求所在的 anyio 取消域关掉: 域内每次 await 都会被
    反复补投取消, 而 except Exception 接不住 CancelledError。所以 stream_chat 的 finally 兜底
    必须派任务、不能 await —— 一旦有人"简化"回 await, 真机上一按停止半截话就丢。
    这条只能锁源码形状: 测试进程里没法忠实复现 ASGI 的流式取消(试过 Task.cancel() —— 坏代码
    也过; 试过 anyio.CancelScope —— 它连测试自己的 DB 连接一起撕掉, 好坏都拿不到行)。
    行为正确性是在活服务上验的: 客户端读几块就断开, /sessions/{id}/messages 里应当出现
    一条 meta.interrupted=true 的半截回复。"""
    src = Path(__file__).resolve().parent.parent / "src" / "echo" / "services" / "chat.py"
    body = src.read_text(encoding="utf-8")
    assert "finally:" in body, "chat.py 里找不到 finally 兜底块"
    block = body.split("finally:", 1)[1].split("\n    async def ", 1)[0]
    assert "self._spawn_bg(self._persist_reply" in block, "兜底落库必须走脱离取消域的任务(_spawn_bg)"
    assert "await self._persist_reply" not in block, (
        "finally 里不能 await 写库: 客户端断开时整条请求正被取消, 这个 await 会跟着一起死, "
        "半截回复就丢了(而且 except Exception 接不住 CancelledError)")
    # 契约的根基在 _spawn_bg 本身: 有人把它"简化"成 await, 上面两条就全成了摆设
    spawn = body.split("def _spawn_bg", 1)[1].split("\n    def ", 1)[0]
    assert "create_task(" in spawn, "_spawn_bg 必须派后台任务, 不能在原地 await"


async def test_background_extract_task_referenced(svc):
    service, gw, db = svc
    sid = await _make_session(db)
    service.cfg.memory.auto_extract = True
    calls = []

    async def fake_extract(recent):
        calls.append(list(recent))

    service.memory.extract_from_conversation = fake_extract
    await _collect(service.stream_chat(sid, "你好"))
    for _ in range(100):
        if calls:
            break
        await asyncio.sleep(0.02)
    assert calls, "对话完成后应派发后台抽取任务"
    # 任务集合最终自动清空(完成回调 discard 生效)
    for _ in range(100):
        if not service._bg:
            break
        await asyncio.sleep(0.02)
    assert not service._bg


async def test_two_devices_chat_at_the_same_time(svc):
    """手机+电脑同时发消息是常态: 并发写同一库不能报锁错, 也不能吞掉任何一轮."""
    service, gw, db = svc
    sid = await _make_session(db)
    results = await asyncio.gather(
        *[_collect(service.stream_chat(sid, f"并发{i}")) for i in range(4)],
        return_exceptions=True)
    bad = [r for r in results if isinstance(r, Exception)]
    assert not bad, f"并发对话抛出异常: {bad}"
    async with db() as s:
        users = (await s.execute(
            select(Message).where(Message.role == "user"))).scalars().all()
        replies = (await s.execute(
            select(Message).where(Message.role == "assistant"))).scalars().all()
    assert len(users) == 4 and len(replies) == 4


async def test_compact_folds_the_window_tail_not_only_the_oldest(tmp_path, db):
    """滚动压缩必须吃进"窗口外的尾部": 只压最早的 40 条会让长对话中段永久消失."""
    import datetime as dt

    from echo.agent.compaction import maybe_compact
    cfg = make_test_cfg(tmp_path)
    cfg.llm.max_history = 20
    cfg.memory.summarize_after = 40
    gw = FakeGateway(cfg)
    seen = {}

    async def fake_complete(messages, **kw):
        seen["transcript"] = messages[1]["content"]
        return "新的摘要"

    gw.complete = fake_complete
    sid = await _make_session(db)
    base = dt.datetime(2026, 9, 1, 0, 0, 0)
    async with db() as s, s.begin():
        for i in range(90):
            s.add(Message(session_id=sid, role="user", content=f"第{i}条",
                          created_at=base + dt.timedelta(seconds=i)))

    await maybe_compact(cfg, gw, db, sid)
    t = seen["transcript"]
    assert "第69条" in t, "窗口外最新的消息没进摘要池 → 这段对话永久既不在窗口也不在摘要"
    assert "第30条" in t and "第29条" not in t, "应只取窗口外的尾部 40 条"
    assert "第70条" not in t, "仍在检索窗口里的消息不必压缩"
    async with db() as s:
        sess = await s.get(Session_, sid)
    assert sess.summary == "新的摘要"


def test_interrupted_reply_is_flagged_when_fed_back():
    """被打断的回复停在半句上。原样喂回模型, 它会把自己的半截话当成说完了的定论接着编。
    这条锁的是 meta.interrupted 要一路走到 history_item, 不只是给前端画一枚标签。"""
    from echo.agent.context import ContextBuilder

    cut = ContextBuilder.history_item(Message(
        role="assistant", content="建议你先把记忆分成", meta={"interrupted": True}))
    assert cut["role"] == "assistant" and "打断" in cut["content"]
    assert cut["content"].startswith("建议你先把记忆分成"), "注记只能追加, 不能改写用户实际看到的那半句"

    whole = ContextBuilder.history_item(Message(role="assistant", content="说完了。", meta={}))
    assert whole["content"] == "说完了。", "没被打断的回复不该被加戏"

    user = ContextBuilder.history_item(Message(role="user", content="打断我一下",
                                               meta={"interrupted": True}))
    assert user["content"] == "打断我一下", "注记只针对助手自己的半截话"


async def test_compact_skips_when_already_running(tmp_path, db):
    """同一会话的压缩在飞时, 后到的调用直接放弃: 两个任务读同一个旧摘要各写各的,
    先启动的可能后完成, 把更新的摘要覆盖回去。塞住网关模拟慢 LLM,
    第二个调用应在第一个结束前就返回且不产生第二次摘要调用。"""
    import asyncio as aio
    import datetime as dt

    from echo.agent import compaction
    cfg = make_test_cfg(tmp_path)
    cfg.llm.max_history = 1          # 窗口=1, 两条消息就有一条进压缩池, 压缩真正走到 LLM
    cfg.memory.summarize_after = 2
    gw = FakeGateway(cfg)
    gate = aio.Event()
    calls = []

    async def fake_complete(messages, **kw):
        calls.append(messages)
        await gate.wait()          # 第一轮压缩卡在 LLM 上不返回
        return "慢摘要"

    gw.complete = fake_complete
    sid = await _make_session(db)
    async with db() as s, s.begin():
        s.add(Message(session_id=sid, role="user", content="一", created_at=dt.datetime(2026, 9, 1)))
        s.add(Message(session_id=sid, role="assistant", content="二", created_at=dt.datetime(2026, 9, 1, 0, 0, 1)))

    first = aio.create_task(compaction.maybe_compact(cfg, gw, db, sid))
    # 等第一轮真正卡到 gate 上: 到达前的 DB 轮询耗时随机器负载浮动,
    # 固定 sleep 在慢机/高载下会偶发不够, 第二个调用就没被 in-flight 守卫拦住
    for _ in range(500):
        if calls:
            break
        await aio.sleep(0.01)
    await compaction.maybe_compact(cfg, gw, db, sid)   # 应被 in-flight 守卫直接跳过
    assert len(calls) == 1, "压缩在飞时第二个调用不应再发起 LLM 摘要"
    gate.set()
    await first
    async with db() as s:
        sess = await s.get(Session_, sid)
    assert sess.summary == "慢摘要"


async def test_tool_execution_error_becomes_tool_result(tmp_path):
    """工具执行炸了不能炸整条聊天流: 错误作为回执回填给模型, 循环照常走完.

    以前只兜了参数 JSON 解析; 模型给 snooze_days:"三天" 这类类型偏差会让
    ValueError 一路穿透到 SSE error, 且模型永远收不到 tool 结果无法继续。
    """
    from echo.agent.loop import AgentLoop

    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    gw.script = [
        {"content": "", "tool_calls": [{"id": "c1", "name": "snooze_task",
                                        "args": json.dumps({"task_id": "x", "snooze_days": "三天"})}]},
        {"content": "那个时间我没看懂, 请再说一次具体延后几天"},
    ]

    class BoomTools:
        defs: list = []

        async def execute(self, name, args, message_id=None):
            raise ValueError("invalid literal for int()")

    evs = []
    async for ev in AgentLoop(gw, BoomTools()).run(
            [{"role": "user", "content": "把那件事延后一下"}]):
        evs.append(ev)

    tool = [e for e in evs if e["type"] == "tool"]
    assert len(tool) == 1
    assert tool[0]["result"]["ok"] is False
    assert "工具执行失败" in tool[0]["result"]["error"]
    final = [e for e in evs if e["type"] == "final"][-1]
    assert "再说一次" in final["content"], "第二轮模型必须照常执行"
