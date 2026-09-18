"""ChatService 测试: 上下文不重复 / 工具循环 / 情绪剥离 / 中断兜底落库."""
import asyncio
import json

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


async def test_interrupted_stream_persists_partial(svc):
    service, gw, db = svc
    sid = await _make_session(db)
    gw.script = [{"content": "写到一半的回复"}]
    gw.fail_mid_stream = True

    with pytest.raises(RuntimeError):
        async for _ in service.stream_chat(sid, "讲点什么"):
            pass

    async with db() as s:
        msgs = (await s.execute(
            select(Message).order_by(Message.created_at, Message.id))).scalars().all()
    assert [m.role for m in msgs] == ["user", "assistant"]
    a = msgs[1]
    assert a.content == "写到一半的回复"
    assert a.meta.get("interrupted") is True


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
