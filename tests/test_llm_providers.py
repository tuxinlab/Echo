"""模型供应商档案(T46): 每家供应商各存一份连接(密钥/地址/模型), 启用哪家就把哪家的连接
写到运行时字段. 这里钉住密钥不丢/不漏、切换写对地方、旧配置能归档、本机端点免密钥."""
import json

import pytest
from fastapi.testclient import TestClient

from conftest import FakeGateway, make_test_cfg
from echo.api import create_app
from echo.api import state as api_state
from echo.config import Config, key_required, load_config

REMOTE = "https://api.deepseek.com"
LOCAL = "http://127.0.0.1:11434/v1"


def cfg_with(tmp_path, **llm) -> Config:
    cfg = make_test_cfg(tmp_path, llm={"base_url": REMOTE, "api_key": "k-old", "model": "m-old",
                                       "saved_models": ["m-old", "m-extra"], **llm})
    cfg._path = tmp_path / "config.yaml"
    return cfg


# ---- 纯函数 / 配置层 ----

@pytest.mark.parametrize("base,need", [
    (REMOTE, True), ("https://open.bigmodel.cn/api/paas/v4", True), ("not a url", True),
    (LOCAL, False), ("http://localhost:1234/v1", False), ("http://[::1]:8080/v1", False),
])
def test_key_required_only_for_remote(base, need):
    assert key_required(base) is need


def test_import_archives_flat_connection_once(tmp_path):
    cfg = cfg_with(tmp_path)
    prof = cfg.import_llm_provider("deepseek")
    assert cfg.llm.provider == "deepseek"
    assert prof.api_key == "k-old" and prof.base_url == REMOTE and prof.model == "m-old"
    assert prof.models == ["m-old", "m-extra"]          # 旧的扁平列表一并带过来
    cfg.upsert_llm_provider("deepseek", {"model": "m-extra"})
    again = cfg.import_llm_provider("deepseek")          # 已有档案: 原样返回, 不拿平铺字段覆盖
    assert again.model == "m-extra"


def test_import_keeps_env_key_out_of_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHO_LLM_API_KEY", "from-env")
    cfg = cfg_with(tmp_path)
    cfg.apply_env()
    prof = cfg.import_llm_provider("deepseek")
    assert prof.api_key == "", "环境变量给的密钥不能落进档案(档案会写回文件)"
    assert cfg.llm.api_key == "from-env"                 # 进程内仍是 env 的值


def test_upsert_keeps_key_when_blank_and_normalizes_models(tmp_path):
    cfg = cfg_with(tmp_path)
    cfg.upsert_llm_provider("glm", {"base_url": "https://x/v1", "api_key": "k-1"})
    cfg.upsert_llm_provider("glm", {"models": [" b ", "a", "a", "", "c"], "api_key": ""})
    p = cfg.llm.providers["glm"]
    assert p.api_key == "k-1", "留空 = 保留原密钥"
    assert p.models == ["b", "a", "c"], "去空白、去重、保持顺序"
    cfg.upsert_llm_provider("glm", {"api_key": "k-2"})
    assert cfg.llm.providers["glm"].api_key == "k-2"     # 显式给了新值才替换


@pytest.mark.parametrize("bad", ["DeepSeek", "a b", "", "x/y", "a" * 41])
def test_upsert_rejects_bad_ids(tmp_path, bad):
    with pytest.raises(ValueError):
        cfg_with(tmp_path).upsert_llm_provider(bad, {"base_url": REMOTE})


def test_activate_writes_chosen_provider_into_runtime_fields(tmp_path):
    cfg = cfg_with(tmp_path)
    cfg.import_llm_provider("deepseek")
    cfg.upsert_llm_provider("glm", {"base_url": "https://glm/v1", "api_key": "k-glm",
                                    "models": ["GLM-5.3", "GLM-5.3-Flash"]})
    cfg.activate_llm_provider("glm", "GLM-5.3-Flash")
    assert (cfg.llm.base_url, cfg.llm.api_key, cfg.llm.model) == ("https://glm/v1", "k-glm", "GLM-5.3-Flash")
    assert cfg.llm.provider == "glm" and cfg.llm.providers["glm"].model == "GLM-5.3-Flash"
    cfg.activate_llm_provider("deepseek")                # 切回去: 密钥/地址/上次的模型都还在
    assert (cfg.llm.base_url, cfg.llm.api_key, cfg.llm.model) == (REMOTE, "k-old", "m-old")


def test_activate_uses_first_model_when_none_selected(tmp_path):
    cfg = cfg_with(tmp_path)
    cfg.upsert_llm_provider("x", {"base_url": REMOTE, "api_key": "k", "models": ["a", "b"]})
    cfg.activate_llm_provider("x")
    assert cfg.llm.model == "a"


@pytest.mark.parametrize("patch,message", [
    ({"base_url": REMOTE, "api_key": "k"}, "模型"),       # 没有模型
    ({"api_key": "k", "models": ["a"]}, "地址"),          # 没有地址
    ({"base_url": REMOTE, "models": ["a"]}, "API Key"),   # 远端缺密钥
])
def test_activate_refuses_incomplete_profiles(tmp_path, patch, message):
    cfg = cfg_with(tmp_path)
    cfg.upsert_llm_provider("x", patch)
    with pytest.raises(ValueError, match=message):
        cfg.activate_llm_provider("x")
    assert cfg.llm.model == "m-old", "拒绝启用时不能动正在服务的连接"


def test_local_endpoint_needs_no_key_and_drops_previous_key(tmp_path):
    cfg = cfg_with(tmp_path)
    cfg.import_llm_provider("deepseek")
    cfg.upsert_llm_provider("ollama", {"base_url": LOCAL, "models": ["qwen3:8b"]})
    cfg.activate_llm_provider("ollama")
    assert cfg.llm.api_key == "", "切到本机端点不能还带着上一家的密钥"
    from echo.llm.gateway import LLMGateway
    assert LLMGateway(cfg).configured is True
    cfg.llm.base_url, cfg.llm.api_key, cfg.llm.model = REMOTE, "", "m"
    assert LLMGateway(cfg).configured is False, "远端没有密钥仍算未配置"


def test_saving_active_provider_applies_immediately(tmp_path):
    cfg = cfg_with(tmp_path)
    cfg.import_llm_provider("deepseek")
    cfg.upsert_llm_provider("deepseek", {"api_key": "k-new", "base_url": "https://api.deepseek.com/v1"})
    assert (cfg.llm.api_key, cfg.llm.base_url) == ("k-new", "https://api.deepseek.com/v1")
    cfg.upsert_llm_provider("other", {"base_url": REMOTE, "api_key": "k-other", "models": ["z"]})
    assert cfg.llm.api_key == "k-new", "改别家不影响正在用的连接"


def test_active_provider_cannot_be_removed(tmp_path):
    cfg = cfg_with(tmp_path)
    cfg.import_llm_provider("deepseek")
    with pytest.raises(ValueError, match="正在使用"):
        cfg.remove_llm_provider("deepseek")
    cfg.upsert_llm_provider("other", {"base_url": REMOTE, "api_key": "k", "models": ["z"]})
    cfg.activate_llm_provider("other")
    cfg.remove_llm_provider("deepseek")
    assert "deepseek" not in cfg.llm.providers and "k-old" not in json.dumps(cfg.model_dump())


def test_env_locked_fields_survive_activation(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHO_LLM_MODEL", "forced-by-env")
    cfg = cfg_with(tmp_path)
    cfg.apply_env()
    cfg.upsert_llm_provider("x", {"base_url": REMOTE, "api_key": "k", "models": ["a"]})
    cfg.activate_llm_provider("x")
    assert cfg.llm.model == "forced-by-env", "环境变量锁定的字段不被档案覆盖"


def test_public_dict_and_generic_put_never_leak_or_wipe_profile_keys(tmp_path):
    cfg = cfg_with(tmp_path)
    cfg.upsert_llm_provider("glm", {"base_url": "https://glm/v1", "api_key": "k-glm",
                                    "models": ["GLM-5.3"]})
    public = cfg.public_dict()
    assert public["llm"]["providers"]["glm"]["api_key"] == ""
    assert public["llm"]["providers"]["glm"]["api_key_set"] is True
    assert "k-glm" not in json.dumps(public)
    # 通用 PUT /api/config 带上 providers(旧客户端/手工调 API): 留空的密钥沿用已存的
    cfg.apply_edit({"llm": {"providers": {"glm": {"models": ["GLM-5.3", "GLM-4.7"], "api_key": ""}}}})
    assert cfg.llm.providers["glm"].api_key == "k-glm"
    assert cfg.llm.providers["glm"].models == ["GLM-5.3", "GLM-4.7"]


def test_profiles_survive_save_and_load(tmp_path):
    cfg = cfg_with(tmp_path)
    cfg.import_llm_provider("deepseek")
    cfg.upsert_llm_provider("glm", {"base_url": "https://glm/v1", "api_key": "k-glm", "models": ["GLM-5.3"]})
    cfg.activate_llm_provider("glm")
    cfg.save_to_file()
    back = load_config(cfg._path)
    assert back.llm.provider == "glm"
    assert back.llm.providers["glm"].api_key == "k-glm"
    assert back.llm.providers["deepseek"].api_key == "k-old"
    assert (back.llm.base_url, back.llm.model) == ("https://glm/v1", "GLM-5.3")


# ---- HTTP 接口 ----

@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg = make_test_cfg(tmp_path, llm={"base_url": REMOTE, "api_key": "k-old", "model": "m-old"})
    fake = FakeGateway(cfg)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: fake)
    with TestClient(create_app(cfg)) as c:
        yield c, cfg


class TestProviderApi:
    def test_full_flow_switch_provider_and_model(self, client):
        c, cfg = client
        c.post("/api/llm/providers/import", json={"id": "deepseek"}).raise_for_status()
        r = c.put("/api/llm/providers/glm", json={
            "base_url": "https://open.bigmodel.cn/api/paas/v4", "api_key": "k-glm",
            "models": ["GLM-5.3", "GLM-5.3-Flash"]}).json()
        assert r["provider"]["api_key_set"] is True and r["active"]["provider"] == "deepseek"
        a = c.post("/api/llm/providers/glm/activate", json={"model": "GLM-5.3-Flash"}).json()
        assert a["persisted"] is True and a["version"] == cfg.disk_version(), "回执带版本号: 页面随后改全局项要用"
        assert a["active"] == {"provider": "glm", "model": "GLM-5.3-Flash",
                               "base_url": "https://open.bigmodel.cn/api/paas/v4", "key_required": True}
        assert (cfg.llm.api_key, cfg.llm.model) == ("k-glm", "GLM-5.3-Flash")

    def test_settings_and_config_never_echo_keys(self, client):
        c, _ = client
        c.post("/api/llm/providers/import", json={"id": "deepseek"})
        c.put("/api/llm/providers/glm", json={"base_url": "https://glm/v1", "api_key": "k-glm", "models": ["a"]})
        for url in ("/api/llm/settings", "/api/config"):
            body = c.get(url).text
            assert "k-glm" not in body and "k-old" not in body, url
        s = c.get("/api/llm/settings").json()
        assert {p["id"] for p in s["providers"]} == {"deepseek", "glm"}
        assert s["active"]["provider"] == "deepseek" and s["embedding"]["api_key_set"] is False
        # 密钥原文只能按"档案里的密钥"这条白名单显式取
        assert c.get("/api/config/secret", params={"field": "llm.providers.glm.api_key"}).json() == {"value": "k-glm"}
        assert c.get("/api/config/secret", params={"field": "llm.providers.glm.base_url"}).status_code == 400
        assert c.get("/api/config/secret", params={"field": "llm.providers.glm.models"}).status_code == 400

    def test_activate_errors_are_400_and_delete_active_is_409(self, client):
        c, _ = client
        c.post("/api/llm/providers/import", json={"id": "deepseek"})
        c.put("/api/llm/providers/x", json={"base_url": REMOTE, "models": ["a"]})
        r = c.post("/api/llm/providers/x/activate")
        assert r.status_code == 400 and "API Key" in r.json()["detail"]
        assert c.post("/api/llm/providers/nope/activate").status_code == 400
        assert c.delete("/api/llm/providers/deepseek").status_code == 409
        assert c.put("/api/llm/providers/Bad", json={}).status_code == 400
        assert c.put("/api/llm/providers/glm", json={"models": "not-a-list"}).status_code == 400

    def test_persisted_to_disk(self, client):
        c, cfg = client
        c.put("/api/llm/providers/glm", json={"base_url": "https://glm/v1", "api_key": "k-glm", "models": ["a"]})
        back = load_config(cfg._path)
        assert back.llm.providers["glm"].api_key == "k-glm"


class _FakeModelsPage:
    def __init__(self, ids):
        self.data = [type("M", (), {"id": i})() for i in ids]


def test_discover_lists_models_and_applies_key_rules(client, monkeypatch):
    c, _ = client
    seen = {}

    class FakeClient:
        def __init__(self, base_url, api_key, timeout, max_retries):
            seen.update(base_url=base_url, api_key=api_key)

        class models:
            @staticmethod
            async def list():
                return _FakeModelsPage(["b-model", "a-model", "b-model"])

    monkeypatch.setattr("openai.AsyncOpenAI", FakeClient)
    # 远端没给密钥: 不发请求
    r = c.post("/api/llm/discover", json={"base_url": REMOTE}).json()
    assert r["ok"] is False and "API Key" in r["error"] and seen == {}
    r = c.post("/api/llm/discover", json={"base_url": REMOTE + "/", "api_key": "k"}).json()
    assert r == {"ok": True, "models": ["a-model", "b-model"]} and seen["base_url"] == REMOTE
    # 本机端点不需要密钥
    r = c.post("/api/llm/discover", json={"base_url": LOCAL}).json()
    assert r["ok"] is True and seen["api_key"] == "empty"


def test_discover_keeps_only_chat_models(client, monkeypatch):
    """方舟的 /models 把视频/图片生成、embedding 也列出来 —— 存进对话模型列表只会选到就跑不通."""
    c, _ = client

    def m(id, **extra):
        return type("M", (), {"id": id, "model_extra": extra})()

    class FakeClient:
        def __init__(self, **_):
            pass

        class models:
            @staticmethod
            async def list():
                page = _FakeModelsPage([])
                page.data = [
                    m("chat-a", api_supported={"chat/completions": True}),
                    m("video-b", api_supported={"contents/generations": True}),
                    m("embed-c", api_supported={"embeddings": True}),
                    m("plain-d"),                       # 没有元数据: 放行
                    m("img-e", domain="ImageGeneration"),
                ]
                return page

    monkeypatch.setattr("openai.AsyncOpenAI", FakeClient)
    r = c.post("/api/llm/discover", json={"base_url": REMOTE, "api_key": "k"}).json()
    assert r["models"] == ["chat-a", "plain-d"]


def test_provider_test_falls_back_to_saved_key(client, monkeypatch):
    c, _ = client
    c.put("/api/llm/providers/glm", json={"base_url": "https://glm/v1", "api_key": "k-glm", "models": ["a", "b"]})
    calls = []

    async def fake_probe(base_url, model, api_key, thinking=None):
        calls.append((base_url, model, api_key, thinking))
        return {"ok": True, "reply": "在的"}

    import echo.api.routes.llm as llm_routes
    monkeypatch.setattr(llm_routes, "probe_llm", fake_probe)
    assert c.post("/api/llm/providers/glm/test", json={"model": "b"}).json()["ok"] is True
    # 测试连接要带当前思考档位: 真实对话会发这个参数, 不发就测不出"测通了、一用就 400"
    assert calls == [("https://glm/v1", "b", "k-glm", "low")], "表单里没填密钥时用档案里已存的"
    c.post("/api/llm/providers/glm/test", json={"model": "a", "api_key": "typed"})
    assert calls[-1] == ("https://glm/v1", "a", "typed", "low"), "表单里填了就用表单的(可以先测再存)"
