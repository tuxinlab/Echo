"""测试公共设施: 真实 SQLite(临时目录) + 假 LLM 网关."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from echo.config import Config, EmbedCfg, LLMCfg
from echo.db import build_engine, init_db, make_sessionmaker


def make_test_cfg(tmp_path: Path, **kw) -> Config:
    opts: dict = dict(
        llm=LLMCfg(base_url="http://test", api_key="k", model="test-model"),
        embedding=EmbedCfg(enabled=False),  # 默认走 FTS 回退, 向量路径单独开
    )
    opts.update(kw)
    cfg = Config(**opts)
    cfg.storage.data_dir = str(tmp_path / "data")
    return cfg


@pytest.fixture
async def db(tmp_path):
    engine = build_engine(tmp_path / "test.db")
    await init_db(engine)
    sm = make_sessionmaker(engine)
    yield sm
    await engine.dispose()


class FakeGateway:
    """脚本化 LLM 网关: astream 按 script 逐轮回放, complete 按 system 关键词分流."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.script: list[dict] = [{"content": "收到"}]
        self.chat_calls: list[list[dict]] = []  # 每次 astream 收到的 msgs 快照
        self.extract_reply = "[]"
        self.merge_reply = '{"action":"add"}'
        self.plan_reply = '{"top": [], "priorities": [], "note": ""}'
        self.embed_calls = 0
        self.fail_mid_stream = False   # True: 第一个 delta 后抛异常
        self._round = 0
        self._client = object()        # reload 置 None 模拟客户端重建
        self._embed_client = object()

    @property
    def configured(self) -> bool:
        return True

    def reload(self) -> None:
        self._client = None
        self._embed_client = None

    def vision_ok(self, mimes):
        return bool(self.cfg.llm.vision_model) and any(m.startswith("image/") for m in mimes)

    @staticmethod
    def image_data_url(path, mime):
        return f"data:{mime};base64,ZmFrZQ=="

    async def astream(self, messages, tools=None, model=None, temperature=None):
        self.chat_calls.append([dict(m) for m in messages])
        cur = self.script[min(self._round, len(self.script) - 1)]
        self._round += 1
        if cur["content"]:
            for i, line in enumerate(cur["content"].split("\n")):
                yield {"type": "delta", "text": line + ("\n" if i else "")}
                if self.fail_mid_stream:
                    raise RuntimeError("流中途失败")
        yield {"type": "end", "content": cur["content"],
               "tool_calls": cur.get("tool_calls", []), "finish_reason": "stop"}

    async def complete(self, messages, model=None, temperature=0.3, max_tokens=None):
        sys = messages[0]["content"]
        if "记忆抽取器" in sys:
            return self.extract_reply
        if "记忆合并器" in sys:
            return self.merge_reply
        if "任务规划器" in sys:
            return self.plan_reply
        return "好的"

    async def embed_one(self, text):
        self.embed_calls += 1
        if not self.cfg.embedding_ready:
            return None
        seed = abs(hash(text)) % (2 ** 32)
        rng = np.random.default_rng(seed)
        v = rng.random(8, dtype=np.float32)
        return v / np.linalg.norm(v)
