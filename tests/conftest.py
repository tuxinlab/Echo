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
    cfg._path = tmp_path / "config.yaml"   # 落盘目标(文件不预建: disk_version 为空, 首次 PUT 放行)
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
        # 真网关有这个字段(/api/settings 的「用量」读它); 假网关漏了它,
        # 那条路由在测试里一直 500, 没人发现
        self.usage: dict = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
        self.extract_reply = "[]"
        self.merge_reply = '{"action":"add"}'
        self.plan_reply = '{"top": [], "priorities": [], "note": ""}'
        self.reflect_reply = "[]"
        self.conflict_reply = "[]"
        self.rewrite_reply = ""          # 查询改写(T36): 空 = 改写器没给出关键词
        self.embed_calls = 0
        self.fail_mid_stream = False   # True: 第一个 delta 后抛异常
        self.last_call: dict = {}      # 最近一次 astream 的 model/thinking/provider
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
        # 与真实网关同规: 有图就走多模态, 视觉模型仅是可选覆盖
        return any(m.startswith("image/") for m in mimes)

    @staticmethod
    def image_data_url(path, mime):
        return f"data:{mime};base64,ZmFrZQ=="

    async def astream(self, messages, tools=None, model=None, temperature=None,
                      thinking=None, provider=None):
        self.chat_calls.append([dict(m) for m in messages])
        # 会话级选择原样记下来: 测试要能断言"这一轮到底走的是谁/哪档"
        self.last_call = {"model": model, "thinking": thinking, "provider": provider}
        cur = self.script[min(self._round, len(self.script) - 1)]
        self._round += 1
        if cur["content"]:
            for i, line in enumerate(cur["content"].split("\n")):
                yield {"type": "delta", "text": line + ("\n" if i else "")}
                if self.fail_mid_stream:
                    raise RuntimeError("流中途失败")
        yield {"type": "end", "content": cur["content"],
               "tool_calls": cur.get("tool_calls", []), "finish_reason": "stop"}

    async def complete(self, messages, model=None, temperature=0.3, max_tokens=None,
                       thinking=None, provider=None):
        sys = messages[0]["content"]
        if "记忆抽取器" in sys:
            return self.extract_reply
        if "记忆合并器" in sys:
            return self.merge_reply
        if "任务规划器" in sys:
            return self.plan_reply
        if "记忆整理器" in sys:
            return self.reflect_reply
        if "矛盾审查器" in sys:
            return self.conflict_reply
        if "查询改写器" in sys:
            return self.rewrite_reply
        return "好的"

    async def embed(self, texts):
        out = []
        for t in texts:
            v = await self.embed_one(t)
            if v is None:
                return None
            out.append(v)
        return out

    async def embed_one(self, text):
        self.embed_calls += 1
        if not self.cfg.embedding_ready:
            return None
        # crc32 而不是 hash(): 后者每个进程盐值不同, 依赖"不同文本相似度低"的测试会跨进程翻车
        import zlib
        seed = zlib.crc32(text.encode("utf-8"))
        rng = np.random.default_rng(seed)
        v = rng.random(8, dtype=np.float32)
        return v / np.linalg.norm(v)


@pytest.fixture
def client(tmp_path, monkeypatch):
    """带 app 的 TestClient + 脚本化网关. test_api.py 里有一份同名定义(历史原因),
    新测试统一用这份(放 conftest 才能跨文件共享)."""
    from fastapi.testclient import TestClient

    from echo.api import create_app
    from echo.api import state as api_state

    cfg = make_test_cfg(tmp_path)
    fake = FakeGateway(cfg)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: fake)
    app = create_app(cfg)
    with TestClient(app) as c:
        yield c, fake
