"""配置枚举与范围: 前端下拉的选项值必须与后端认的值一一对应, 且非法值要拒绝.

动机(用户反馈"参数都一定要对得上"):
- 以前 TriggerCfg.time 无校验, 而调度循环 `except ValueError: continue` 静默跳过 ——
  用户填了 "8点30", 触发器永远不触发且没有任何提示.
- 以前 style / memory.backend / push.provider 无校验, 未知值会静默退回某个默认行为,
  用户以为设置生效了其实没有.
- 数值字段(温度/条数/检索条数)只有前端 min/max 提示, 手打或 API 直连能绕过.
"""
import pytest
from pydantic import ValidationError

from echo.config import LLMCfg, MemoryCfg, PersonaCfg, ProactivityCfg, PushCfg, TriggerCfg

# ---- 时间格式: 静默失效最难查, 必须在保存时就挡住 ----

@pytest.mark.parametrize("t,normalized", [
    ("08:30", "08:30"),
    ("23:59", "23:59"),
    ("00:00", "00:00"),
    ("8:5", "08:05"),      # 单位数补零, 不拒绝(用户手打的常见形态)
    (" 07:05 ", "07:05"),
])
def test_trigger_time_accepts_valid_and_normalizes(t, normalized):
    assert TriggerCfg(name="a", time=t).time == normalized


@pytest.mark.parametrize("bad", [
    "8点30", "25:00", "08:60", "08", "08:30:00", "", "abc", "-1:00",
])
def test_trigger_time_rejects_invalid(bad):
    with pytest.raises(ValidationError):
        TriggerCfg(name="a", time=bad)


def test_dnd_time_allows_empty_but_validates_otherwise():
    """免打扰时段: 空 = 关闭(合法); 非空必须是 HH:MM."""
    p = PersonaCfg(dnd_start="", dnd_end="")
    assert (p.dnd_start, p.dnd_end) == ("", "")
    p = PersonaCfg(dnd_start="23:00", dnd_end="08:00")
    assert (p.dnd_start, p.dnd_end) == ("23:00", "08:00")
    with pytest.raises(ValidationError):
        PersonaCfg(dnd_start="晚上11点")


# ---- 枚举: 未知值会被静默当成默认, 用户看不出没生效 ----

@pytest.mark.parametrize("style", [
    "morning_brief", "daily_plan", "evening_review", "memory_reflection", "custom",
])
def test_trigger_style_accepts_all_frontend_options(style):
    """这张表必须与 web/js/ui/settings.js 的 TRIG_STYLE_KEYS 一致."""
    assert TriggerCfg(name="a", style=style).style == style


def test_trigger_style_rejects_unknown():
    with pytest.raises(ValidationError, match="未知的触发器类型"):
        TriggerCfg(name="a", style="bogus")


def test_trigger_style_empty_falls_back_to_default():
    assert TriggerCfg(name="a", style="").style == "morning_brief"


@pytest.mark.parametrize("backend", ["local", "mem0"])
def test_memory_backend_accepts_known(backend):
    assert MemoryCfg(backend=backend).backend == backend


def test_memory_backend_rejects_unknown():
    with pytest.raises(ValidationError, match="未知的记忆后端"):
        MemoryCfg(backend="bogus")


@pytest.mark.parametrize("provider", ["none", "ntfy", "bark"])
def test_push_provider_accepts_known(provider):
    assert PushCfg(provider=provider).provider == provider


def test_push_provider_rejects_unknown():
    with pytest.raises(ValidationError, match="未知的推送通道"):
        PushCfg(provider="bogus")


# ---- 数值范围: 前端只提示, 后端兜底 ----

@pytest.mark.parametrize("kw", [
    {"retrieval_k": 0}, {"retrieval_k": 999},
    {"max_candidates": 0}, {"max_candidates": 999},
    {"vector_threshold": -0.1}, {"vector_threshold": 1.5},
    {"summarize_after": -1},
])
def test_memory_ranges_reject_out_of_bounds(kw):
    with pytest.raises(ValidationError):
        MemoryCfg(**kw)


@pytest.mark.parametrize("kw", [
    {"temperature": -0.1}, {"temperature": 1.5},
    {"max_history": 0}, {"max_history": 999},
])
def test_llm_ranges_reject_out_of_bounds(kw):
    with pytest.raises(ValidationError):
        LLMCfg(**kw)


@pytest.mark.parametrize("level", [-1, 6, 99])
def test_proactivity_level_rejects_out_of_bounds(level):
    with pytest.raises(ValidationError):
        ProactivityCfg(level=level)


@pytest.mark.parametrize("level", [0, 2, 3, 4, 5])
def test_proactivity_level_accepts_frontend_options(level):
    """前端 PA_LEVEL_KEYS 给的是 0/2/3/4/5(1 视同 2, 故意不列)."""
    assert ProactivityCfg(level=level).level == level


# ---- 思考档位: 各家叫法不同故不硬枚举, 但钳长度防异常值 ----

def test_thinking_length_is_capped():
    assert LLMCfg(thinking="low").thinking == "low"
    assert LLMCfg(thinking="garbage").thinking == "garbage"   # 认不出由网关降级, 不在这里拒绝
    with pytest.raises(ValidationError):
        LLMCfg(thinking="x" * 20)


# ---- 跨字段: 选了通道就得把必填项填齐(只在保存时检查) ----

def test_push_ready_requires_channel_fields():
    """推送服务是 `if provider == "ntfy" and ntfy_url and ntfy_topic:` —— 缺一项静默跳过.
    加载时不拦(历史配置可能不完整), 保存时(check_ready)必须拦."""
    with pytest.raises(ValueError, match="ntfy_url"):
        PushCfg(provider="ntfy").check_ready()
    with pytest.raises(ValueError, match="ntfy_topic"):
        PushCfg(provider="ntfy", ntfy_url="https://x").check_ready()
    PushCfg(provider="ntfy", ntfy_url="https://x", ntfy_topic="t").check_ready()

    with pytest.raises(ValueError, match="bark_key"):
        PushCfg(provider="bark", bark_url="https://x").check_ready()
    PushCfg(provider="bark", bark_url="https://x", bark_key="k").check_ready()
    PushCfg(provider="none").check_ready()   # 不推送, 无需字段


def test_push_incomplete_config_still_loads():
    """加载路径不能因为跨字段缺失就失败: 升级前存下的不完整配置也要能起后端."""
    assert PushCfg(provider="ntfy").provider == "ntfy"


# ---- 供应商档案: base_url 格式(只在保存/激活时检查) ----

def test_provider_base_url_shape_checked_on_save():
    from echo.config import LLMProviderCfg

    LLMProviderCfg(base_url="https://api.openai.com/v1").check_base_url()
    LLMProviderCfg(base_url="http://127.0.0.1:11434/v1").check_base_url()
    LLMProviderCfg(base_url="").check_base_url()          # 空 = 还没填, 放行
    for bad in ("abc", "api.openai.com", "ftp://x", "//x"):
        with pytest.raises(ValueError, match="http"):
            LLMProviderCfg(base_url=bad).check_base_url()


def test_provider_base_url_not_checked_on_load():
    """历史配置里手改坏的地址不能让后端起不来 —— 构造时不校验, 只在保存时 check."""
    from echo.config import LLMProviderCfg
    assert LLMProviderCfg(base_url="abc").base_url == "abc"


def test_upsert_rejects_bad_base_url():
    from echo.config import Config
    cfg = Config()
    with pytest.raises(ValueError, match="http"):
        cfg.upsert_llm_provider("x", {"base_url": "api.openai.com"})


# ---- 请求体: 字符串字段要有长度上限(超长值先被读进内存, 是廉价的 DoS 面) ----

def test_request_body_string_lengths_are_bounded():
    from echo.api.routes.chat import ChatBody
    from echo.api.routes.events import EventBody
    from echo.api.routes.tasks import TaskBody

    for build in (lambda: TaskBody(title="t", due_at="x" * 100),
                  lambda: EventBody(title="e", at="x" * 100),
                  lambda: ChatBody(content="hi", session_id="a" * 100)):
        with pytest.raises(ValidationError):
            build()
    # 正常值不受影响
    TaskBody(title="t", due_at="2026-01-01 09:00")
    EventBody(title="e", at="2026-01-01")
    ChatBody(content="hi", session_id="a" * 36)
