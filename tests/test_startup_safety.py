"""启动与落盘安全: 冷启动生成配置 / env 密钥不落盘 / 打扰账本原子写 / 迁移失败必须中断.

这几条坏掉时都不报错, 只在用户最想不到的时候咬人(新装即崩、密钥泄到文件、
提醒重发、schema 半迁移), 所以逐条钉死。
"""
import inspect
import json
import logging

import pytest
import yaml
from sqlalchemy import text

from echo import fsio
from echo.config import load_config
from echo.db import build_engine, init_db, migrations
from echo.services.triggers import _load_state, _save_state

# ---- 冷启动: 没有 config.yaml 时必须能自举 ----

def test_cold_start_generates_config_from_template(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for var in ("ECHO_LLM_API_KEY", "ECHO_LLM_BASE_URL", "ECHO_LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)
    cfg = load_config("config.yaml")  # 模板路径写错时这里曾直接 FileNotFoundError
    assert (tmp_path / "config.yaml").exists()
    assert cfg.llm.model, "模板应带默认模型"


def test_cold_start_without_template_raises_actionably(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("echo.config._template_candidates", lambda: [])
    with pytest.raises(FileNotFoundError) as e:
        load_config("config.yaml")
    assert "config.example.yaml" in str(e.value)  # 报错要能告诉用户下一步做什么


# ---- env 覆盖的密钥不得写回配置文件 ----

def test_env_key_not_persisted_by_unrelated_edit(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHO_LLM_API_KEY", "env-only-marker")
    p = tmp_path / "config.yaml"
    p.write_text('llm:\n  api_key: ""\n  model: file-model\n', encoding="utf-8")

    cfg = load_config(p)
    assert cfg.llm.api_key == "env-only-marker"  # 进程内生效
    cfg.apply_edit({"proactivity": {"level": 3}})  # 页面只改了个无关分区
    cfg.save_to_file()

    saved = yaml.safe_load(p.read_text(encoding="utf-8"))
    text_on_disk = p.read_text(encoding="utf-8")
    assert "env-only-marker" not in text_on_disk, "env 注入的密钥被写进了配置文件"
    assert saved["llm"]["api_key"] == ""  # 文件恢复原样, 不是删键导致结构漂移
    assert saved["llm"]["model"] == "file-model"
    assert saved["proactivity"]["level"] == 3


# ---- 手工维护的配置节不得被页面保存吞掉 ----

def test_save_preserves_hand_edited_sections(tmp_path):
    """进程启动后用户手工往文件加的节(如 auth.tokens), 不在本进程内存快照里;
    save_to_file 曾拿启动时的旧快照当底稿回写, 把它们整个吞掉 —— 真实事故:
    页面改一次桌宠配置, 手工配的令牌就没了, 远程客户端随即全部 403。"""
    p = tmp_path / "config.yaml"
    p.write_text('llm:\n  api_key: ""\n  model: m\n', encoding="utf-8")
    cfg = load_config(p)   # 加载时文件里还没有 auth
    # 进程跑着期间, 用户手工编辑了文件
    p.write_text('llm:\n  api_key: ""\n  model: m\nauth:\n  tokens:\n    - t0k3n\n', encoding="utf-8")

    cfg.apply_edit({"proactivity": {"level": 3}})
    cfg.save_to_file()

    saved = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert saved["auth"]["tokens"] == ["t0k3n"], "手工配置节不得被回写吞掉"
    assert saved["proactivity"]["level"] == 3


def test_env_locked_field_keeps_file_value_on_disk(tmp_path, monkeypatch):
    monkeypatch.setenv("ECHO_LLM_MODEL", "env-model")
    p = tmp_path / "config.yaml"
    p.write_text("llm:\n  model: file-model\n", encoding="utf-8")
    cfg = load_config(p)
    assert cfg.llm.model == "env-model"
    cfg.apply_edit({"persona": {"name": "小E"}})
    cfg.save_to_file()
    saved = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert saved["llm"]["model"] == "file-model", "env 优先的字段不应被落盘覆盖"


# ---- 打扰预算账本: 原子写 + 损坏要告警 ----

def test_state_save_roundtrips_without_leftover_tmp(tmp_path):
    path = tmp_path / "triggers_state.json"
    state = {"p2": {"date": "2026-09-18", "count": 1}, "task_due": {"t1": {"date": "2026-09-18"}}}
    _save_state(path, state)
    assert _load_state(path) == state
    assert not (tmp_path / "triggers_state.json.tmp").exists(), "原子替换后不该留下临时文件"


def test_state_save_overwrites_existing(tmp_path):
    path = tmp_path / "triggers_state.json"
    _save_state(path, {"a": 1})
    _save_state(path, {"b": 2})
    assert _load_state(path) == {"b": 2}


@pytest.mark.parametrize("broken", ["{ 半截的 JSON", "[]", "null"])
def test_corrupt_state_falls_back_with_warning(tmp_path, caplog, broken):
    path = tmp_path / "triggers_state.json"
    path.write_text(broken, encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="echo.scheduler"):
        assert _load_state(path) == {}
    assert "账本" in caplog.text, "账本损坏不能静默清零(P2 限额与当天已提醒标记都会丢)"


def test_corrupt_state_then_resaves_clean(tmp_path):
    """损坏 → 空账本运行 → 下次写入要能覆盖成健康文件(不能永久卡在半截状态)."""
    path = tmp_path / "triggers_state.json"
    path.write_text("{ 半截", encoding="utf-8")
    assert _load_state(path) == {}
    _save_state(path, {"task_due": {}})
    assert _load_state(path) == {"task_due": {}}
    assert json.loads(path.read_text(encoding="utf-8")) == {"task_due": {}}


# ---- schema 迁移: 真实失败必须中断, 不能被当成"幂等跳过" ----

async def test_migration_real_failure_aborts_without_bumping_version(tmp_path, monkeypatch):
    engine = build_engine(tmp_path / "bad.db")
    await init_db(engine)  # 正常路径: 建表 + 迁移到 LATEST
    target = migrations.LATEST_SCHEMA_VERSION + 1
    monkeypatch.setattr(migrations, "LATEST_SCHEMA_VERSION", target)
    monkeypatch.setattr(migrations, "MIGRATIONS",
                        list(migrations.MIGRATIONS) + [(target, "必然失败",
                                                        ("SELECT * FROM no_such_table",))])

    async with engine.begin() as conn:
        with pytest.raises(RuntimeError, match="必然失败"):
            await migrations.apply(conn)

    async with engine.connect() as conn:
        version = int((await conn.execute(text("PRAGMA user_version"))).scalar())
    assert version == target - 1, "迁移失败却把 user_version 推上去 = 账面假装已迁移"
    await engine.dispose()


async def test_migration_rerun_stays_idempotent(tmp_path):
    """同一库重复 apply 必须无害(列/表已存在走幂等分支)."""
    engine = build_engine(tmp_path / "twice.db")
    await init_db(engine)
    async with engine.begin() as conn:
        await migrations.apply(conn)
    async with engine.connect() as conn:
        assert (await conn.execute(text("PRAGMA user_version"))).scalar() == (
            migrations.LATEST_SCHEMA_VERSION)
    await engine.dispose()


def test_migrations_expose_idempotent_whitelist():
    """白名单里只该放"已经做过"这类错误, 放宽就等于把真故障吞掉."""
    assert "duplicate column name" in migrations._IDEMPOTENT_MARKS
    assert not any("syntax" in m or "locked" in m for m in migrations._IDEMPOTENT_MARKS)


def test_state_save_uses_shared_atomic_writer():
    """账本落盘走公共的原子写助手(助手本身由 os.replace 保证)."""
    assert "atomic_write_text" in inspect.getsource(_save_state)
    assert "os.replace" in inspect.getsource(fsio.atomic_write_text)


async def test_engine_sets_busy_timeout(db):
    """多设备并发写靠等锁而不是抛 database is locked(超时值显式写死, 不靠驱动默认)."""
    async with db() as s:
        assert (await s.execute(text("PRAGMA busy_timeout"))).scalar() == 5000
        assert (await s.execute(text("PRAGMA journal_mode"))).scalar().lower() == "wal"


# ---- 触发器名称: 账本保留键不可占用(占用了会污染打扰预算/互抢"当天已发"标记) ----

def test_trigger_name_rejects_reserved_and_dangerous():
    import pydantic

    from echo.config import TriggerCfg
    for bad in ("p2", "task_due", "event_due", "intention_revival",
                "intention_revival_fail", "ledger_pruned",
                "daily:x", "_x", " ", ""):
        with pytest.raises(pydantic.ValidationError):
            TriggerCfg(name=bad)
    assert TriggerCfg(name="早安简报").name == "早安简报"


def test_trigger_duplicate_names_rejected(tmp_path):
    from conftest import make_test_cfg
    cfg = make_test_cfg(tmp_path)
    with pytest.raises(ValueError, match="重复"):
        cfg.apply_edit({"triggers": [
            {"name": "早安", "time": "08:00", "enabled": True},
            {"name": "早安", "time": "09:00"},
        ]})
    cfg.apply_edit({"triggers": [{"name": "早安"}, {"name": "晚安"}]})  # 合法
