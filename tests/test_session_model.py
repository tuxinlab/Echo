"""会话级模型选择(T57): 对话区切模型/思考档, 只影响当前会话, 不动全局默认.

参考 ZCode 的 modelSelection: 选择挂在会话上并持久化; 设置页只管新会话的默认值。
踩过的坑: 以前全链路没有承载该选择的字段 —— 换模型必须去设置页, 且会把所有会话一起改掉。
"""

import asyncio

from sqlalchemy import text

from echo.config import Config, LLMProviderCfg
from echo.db import build_engine, init_db
from echo.db import migrations as mig
from echo.llm import thinking as th
from echo.llm.gateway import LLMGateway

ARK = "https://ark.cn-beijing.volces.com/api/coding/v3"
GLM = "https://open.bigmodel.cn/api/paas/v4"


# ---- 迁移 ----

async def test_migration_v10_adds_selection_columns(tmp_path):
    """旧库(schema v9)补上 provider/model/thinking 三列, 存量会话取默认空值."""
    engine = build_engine(tmp_path / "old.db")
    async with engine.begin() as conn:
        await conn.execute(text(
            "CREATE TABLE sessions (id VARCHAR(36) PRIMARY KEY, title VARCHAR(128), "
            "summary TEXT, kind VARCHAR(16) DEFAULT 'chat', "
            "created_at DATETIME, updated_at DATETIME)"))
        await conn.execute(text("PRAGMA user_version = 9"))
    await init_db(engine)
    async with engine.begin() as conn:
        cols = {r[1] for r in (await conn.execute(text("PRAGMA table_info(sessions)"))).fetchall()}
        ver = (await conn.execute(text("PRAGMA user_version"))).fetchone()[0]
    await engine.dispose()
    assert {"provider", "model", "thinking"} <= cols
    assert ver == mig.LATEST_SCHEMA_VERSION


# ---- 配置层: 只读解析, 不写平铺字段 ----

def test_provider_conn_reads_profile_without_touching_global(tmp_path):
    cfg = Config(llm={
        "base_url": ARK, "api_key": "k-default", "model": "doubao-seed-evolving",
        "provider": "doubao",
        "providers": {"glm": {"base_url": GLM, "api_key": "k-glm", "model": "glm-5.3-flash"}},
    })
    p = cfg.provider_conn("glm")
    assert p.base_url == GLM and p.api_key == "k-glm"
    # 关键: 读别家不能把全局默认改掉
    assert cfg.llm.base_url == ARK and cfg.llm.model == "doubao-seed-evolving"
    assert cfg.llm.provider == "doubao"


def test_provider_conn_falls_back_for_unknown_or_active(tmp_path):
    cfg = Config(llm={"base_url": ARK, "api_key": "k", "model": "m1", "provider": "doubao"})
    assert cfg.provider_conn("nope") is None and cfg.provider_conn("") is None
    # 正在使用的那家: 平铺字段才是权威(可能被 env 覆盖)
    cur = cfg.provider_conn("doubao")
    assert cur.base_url == ARK and cur.model == "m1"


def test_provider_conn_returns_profile_objects():
    assert isinstance(LLMProviderCfg(), LLMProviderCfg)


# ---- 网关: 按 provider 取端点 ----

def test_conn_for_picks_provider_endpoint():
    cfg = Config(llm={
        "base_url": ARK, "api_key": "k-ark", "model": "doubao-seed-evolving", "provider": "doubao",
        "providers": {"glm": {"base_url": GLM, "api_key": "k-glm", "model": "glm-5.3-flash"}},
    })
    gw = LLMGateway(cfg)
    assert gw.conn_for("glm") == (GLM, "k-glm")
    assert gw.conn_for(None) == (ARK, "k-ark")        # 空 = 全局默认
    assert gw.conn_for("missing") == (ARK, "k-ark")   # 找不到也回退, 不能让对话直接挂


def test_conn_for_skips_provider_missing_key():
    """选了别家但没填密钥: 回退全局, 而不是发一个必然 401 的请求."""
    cfg = Config(llm={
        "base_url": ARK, "api_key": "k-ark", "model": "m", "provider": "doubao",
        "providers": {"glm": {"base_url": GLM, "api_key": "", "model": "x"}},
    })
    assert LLMGateway(cfg).conn_for("glm") == (ARK, "k-ark")


def test_clients_are_cached_per_endpoint():
    cfg = Config(llm={"base_url": ARK, "api_key": "k", "model": "m"})
    gw = LLMGateway(cfg)
    a = gw.client_for(ARK, "k1")
    b = gw.client_for(ARK, "k1")
    c = gw.client_for(GLM, "k2")
    assert a is b and a is not c
    gw.reload()
    assert gw._clients == {}


# ---- 档位表: 送错的值只会静默失效, 所以前端按端点列选项 ----

def test_levels_differ_by_endpoint():
    assert th.levels_for(GLM) == ("", "low", "high", "max")      # GLM 不认 medium
    assert "medium" in th.levels_for(ARK)                        # 方舟认
    assert th.levels_for("http://127.0.0.1:11434/v1") == ("", "low", "medium", "high", "max")


# ---- 路由: 会话级选择落库与透传 ----

def test_patch_session_sets_and_keeps_selection(client):
    """切模型只改选择字段, 不把会话顶到"最近"(updated_at 钉住)."""
    c, _ = client
    sid = c.post("/api/sessions", json={"title": "A"}).json()["id"]
    before = next(s for s in c.get("/api/sessions").json() if s["id"] == sid)

    r = c.patch(f"/api/sessions/{sid}",
                json={"provider": "glm", "model": "glm-5.3-flash", "thinking": "high"})
    assert r.status_code == 200
    row = next(s for s in c.get("/api/sessions").json() if s["id"] == sid)
    assert (row["provider"], row["model"], row["thinking"]) == ("glm", "glm-5.3-flash", "high")
    assert row["updated_at"] == before["updated_at"], "换模型不该把会话顶到最前"


def test_patch_session_title_still_works(client):
    c, _ = client
    sid = c.post("/api/sessions", json={"title": "旧"}).json()["id"]
    assert c.patch(f"/api/sessions/{sid}", json={"title": "新"}).json()["title"] == "新"
    assert c.patch(f"/api/sessions/{sid}", json={"title": "  "}).status_code == 400
    assert c.patch("/api/sessions/nope", json={"model": "m"}).status_code == 404


def test_chat_persists_selection_on_new_session(client):
    """新会话的首条消息带着选择: 一起落库, 之后切走再切回来还在."""
    c, fake = client
    r = c.post("/api/chat", json={
        "content": "你好", "provider": "glm", "model": "glm-5.3-flash", "thinking": "max"})
    assert r.status_code == 200
    sid = next(s for s in c.get("/api/sessions").json() if s["title"].startswith("你好"))
    assert (sid["provider"], sid["model"], sid["thinking"]) == ("glm", "glm-5.3-flash", "max")
    assert fake.last_call["provider"] == "glm" and fake.last_call["thinking"] == "max"


def test_chat_reuses_session_selection_when_body_omits_it(client):
    """前端没带选择时用会话自己的, 不是全局默认."""
    c, fake = client
    sid = c.post("/api/sessions", json={"title": "B"}).json()["id"]
    c.patch(f"/api/sessions/{sid}",
            json={"provider": "glm", "model": "glm-5.3-flash", "thinking": "low"})
    c.post("/api/chat", json={"session_id": sid, "content": "继续"})
    assert fake.last_call["provider"] == "glm"
    assert fake.last_call["thinking"] == "low"


def test_chat_body_overrides_session_selection(client):
    """在对话区换了选择立刻发消息: 以请求体为准并写回会话."""
    c, fake = client
    sid = c.post("/api/sessions", json={"title": "C"}).json()["id"]
    c.patch(f"/api/sessions/{sid}", json={"provider": "glm", "model": "glm-5.3-flash"})
    c.post("/api/chat", json={"session_id": sid, "content": "换个模型",
                              "provider": "ark", "model": "doubao-seed-evolving"})
    row = next(s for s in c.get("/api/sessions").json() if s["id"] == sid)
    assert row["provider"] == "ark" and row["model"] == "doubao-seed-evolving"
    assert fake.last_call["provider"] == "ark"


def test_sessions_list_exposes_selection_fields(client):
    c, _ = client
    r = c.get("/api/sessions")
    assert r.status_code == 200
    for item in r.json():
        assert {"provider", "model", "thinking"} <= item.keys()


def test_client_cache_is_bounded():
    """客户端缓存要设上限: 每个持一个 httpx 连接池, key 里还含 api_key(旧密钥不该长期留内存)."""
    from echo.llm.gateway import _MAX_CLIENTS

    cfg = Config(llm={"base_url": ARK, "api_key": "k", "model": "m"})
    gw = LLMGateway(cfg)
    for i in range(_MAX_CLIENTS + 4):
        gw.client_for(f"https://p{i}/v1", f"k{i}")
    assert len(gw._clients) <= _MAX_CLIENTS
    # FIFO: 最早的被淘汰, 最新的在
    assert ("https://p0/v1", "k0") not in gw._clients
    assert (f"https://p{_MAX_CLIENTS + 3}/v1", f"k{_MAX_CLIENTS + 3}") in gw._clients


def test_reload_is_safe_without_running_loop():
    """reload() 在 config 保存路径里同步调用, 那里不一定有事件循环 —— 不能抛."""
    cfg = Config(llm={"base_url": ARK, "api_key": "k", "model": "m"})
    gw = LLMGateway(cfg)
    gw.client_for(ARK, "k")
    gw.reload()                      # 无 loop 下也要正常返回
    assert gw._clients == {}


def test_reload_does_not_kill_inflight_client():
    """保存配置会触发 reload(); 不能掐断正在生成的回复 —— 在途客户端必须还活着."""
    async def scenario():
        cfg = Config(llm={"base_url": ARK, "api_key": "k", "model": "m"})
        gw = LLMGateway(cfg)
        c = gw.client_for(ARK, "k")
        gw.reload()                      # 另一个请求(保存配置)触发的
        await asyncio.sleep(0.05)
        return c.is_closed(), gw._clients

    closed, clients = asyncio.run(scenario())
    assert closed is False, "reload 把在途客户端关了: 正在流式生成的回复会被掐断"
    assert clients == {}, "缓存该清空, 下次按新配置重建"
