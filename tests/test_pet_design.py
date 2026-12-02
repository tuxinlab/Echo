"""T51 参数猫: 设计校验(design.py) / 捏宠与提示词工具(tools.py) / prompts 端点.

参数猫 = 一份 JSON 参数 + 前端程序化渲染; 这里钉死后端侧的规则:
宽松归一(非法字段回退默认不报错)、合并式捏猫(只传要改的字段)、
提示词模板唯一真相源在后端。
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from conftest import FakeGateway, make_test_cfg
from echo.agent.tools import ToolRegistry
from echo.api import create_app
from echo.api import state as api_state
from echo.pet.design import (
    DEFAULT_DESIGN,
    load_design,
    merge_design,
    normalize_design,
    sanitize_design,
)


class FakeHub:
    """录制 broadcast 的假推送总线."""

    def __init__(self):
        self.events: list[dict] = []

    async def broadcast(self, event: dict) -> int:
        self.events.append(event)
        return 1


class TestSanitize:
    def test_合法参数原样通过(self):
        raw = {"body": "#e8933c", "pattern": "tabby", "chubbiness": 1.2,
               "eye_left": "#a5c455", "eye_right": "#5f9dd4", "name": "大橘"}
        ok, out = sanitize_design(raw)
        assert ok
        d = json.loads(out)
        assert d["body"] == "#e8933c" and d["pattern"] == "tabby" and d["name"] == "大橘"
        assert d["eye_left"] != d["eye_right"]  # 异瞳

    def test_非法颜色回退默认不报错(self):
        d, warns = normalize_design({"body": "orange", "eye_left": "#zzz"})
        assert d["body"] == DEFAULT_DESIGN["body"]
        assert d["eye_left"] == DEFAULT_DESIGN["eye_left"]
        assert len(warns) == 2  # 两个坏字段都有警告, 但整体照常归一

    def test_圆胖度钳制与枚举回退(self):
        d, warns = normalize_design({"chubbiness": 3.0, "pattern": "龙猫", "tail": "直的"})
        assert d["chubbiness"] == 1.4
        assert d["pattern"] == DEFAULT_DESIGN["pattern"]
        assert d["tail"] == DEFAULT_DESIGN["tail"]
        assert len(warns) == 3

    def test_spots截断与钳制(self):
        spots = [{"x": 0.5, "y": 0.5, "r": 0.2, "color": "#333"}] * 10
        d, warns = normalize_design({"spots": spots})
        assert len(d["spots"]) == 8
        assert any("8" in w for w in warns)
        bad, _ = normalize_design({"spots": [{"x": "左", "y": 0.5, "r": 0.2}]})
        assert bad["spots"] == []  # 坐标不是数字的整条丢弃

    def test_非对象整体拒绝_文本坏JSON拒绝(self):
        ok, out = sanitize_design(["not", "a", "dict"])
        assert not ok
        ok, out = sanitize_design("{broken json")
        assert not ok and "JSON" in out
        ok, out = sanitize_design("")
        assert ok and json.loads(out)["name"] == "小黑"  # 空 = 默认猫

    def test_merge只动给过的字段(self):
        cur = dict(DEFAULT_DESIGN)
        merged, _ = merge_design(cur, {"body": "#e8933c", "unknown_field": 1})
        assert merged["body"] == "#e8933c"
        assert merged["pattern"] == DEFAULT_DESIGN["pattern"]  # 没给的不变
        assert "unknown_field" not in merged

    def test_load_design坏文本回退默认猫(self):
        d, warns = load_design("{oops")
        assert d == DEFAULT_DESIGN and warns


class TestDesignPetTool:
    """AI 捏猫: 合并写入 persona + 广播热切换; 缺上下文明确报错."""

    @pytest.fixture
    def registry(self, tmp_path):
        cfg = make_test_cfg(tmp_path)
        cfg.persona.pet_design = json.dumps({"body": "#2f2e2c"}, ensure_ascii=False)
        hub = FakeHub()
        reg = ToolRegistry(FakeGateway(cfg), None, cfg=cfg, hub=hub)
        return reg, cfg, hub

    async def test_合并式捏猫落盘并广播(self, registry):
        reg, cfg, hub = registry
        r = await reg.execute("design_pet", {"body": "#e8933c", "name": "大橘"})
        assert r["ok"] is True
        # persona 三件事都到位: 模式切参数猫 + 设计合并(花纹没给, 保持 solid) + 落盘
        assert cfg.persona.pet_mode == "parametric"
        d = json.loads(cfg.persona.pet_design)
        assert d["body"] == "#e8933c" and d["name"] == "大橘" and d["pattern"] == "solid"
        assert hub.events and hub.events[-1]["type"] == "config"  # 桌宠窗口靠它热切换

    async def test_坏颜色进不来_设计不变(self, registry):
        reg, cfg, hub = registry
        before = cfg.persona.pet_design
        r = await reg.execute("design_pet", {"body": "橘色"})
        assert r["ok"] is True  # 宽松: 非法颜色回退默认, 整体照常生效
        d = json.loads(cfg.persona.pet_design)
        assert d["body"] == DEFAULT_DESIGN["body"]  # 原炭黑被回退成默认(不是橘色)
        assert cfg.persona.pet_design != before

    async def test_缺hub明确报错不写配置(self, tmp_path):
        cfg = make_test_cfg(tmp_path)
        reg = ToolRegistry(FakeGateway(cfg), None, cfg=cfg, hub=None)
        r = await reg.execute("design_pet", {"body": "#fff"})
        assert r["ok"] is False and "推送" in r["error"]
        assert cfg.persona.pet_design == ""  # 没动配置

    async def test_draft_prompt描述融入与动作子集(self, registry):
        reg, _, _ = registry
        r = await reg.execute("draft_pet_prompt",
                              {"description": "一只戴橘色围脖的奶牛猫", "actions": ["idle", "click"]})
        assert r["ok"] is True
        assert "戴橘色围脖的奶牛猫" in r["prompt"]
        assert "【角色】" in r["prompt"] and "【镜头】" in r["prompt"]
        assert "以参考图为唯一形象依据" not in r["prompt"]  # 有描述就不再要参考图
        assert r["actions"] == ["idle", "click"]

    async def test_draft_prompt全动作与未知动作过滤(self, registry):
        reg, _, _ = registry
        r = await reg.execute("draft_pet_prompt", {"actions": ["idle", "fly"]})
        assert r["actions"] == ["idle"]
        assert r["unknown_actions"] == ["fly"]
        r2 = await reg.execute("draft_pet_prompt", {})
        assert set(r2["actions"]) == {"idle", "wander", "run", "click"}  # 缺省全动作
        assert "以参考图为唯一形象依据" in r2["prompt"]  # 没描述 = 参考图措辞


class TestPromptsEndpoint:
    def test_prompts_公开端点返回四动作(self, monkeypatch, tmp_path):
        cfg = make_test_cfg(tmp_path)
        monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
        with TestClient(create_app(cfg)) as c:
            r = c.get("/api/pet/prompts")
            assert r.status_code == 200
            body = r.json()
            assert body["ok"] is True
            assert set(body["prompts"]) == {"idle", "wander", "run", "click"}
            assert "【角色】" in body["prompts"]["idle"] and "【时长】" in body["prompts"]["idle"]
