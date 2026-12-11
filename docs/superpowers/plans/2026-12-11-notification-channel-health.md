# 通知渠道健康（送达记账 + 发送测试 + 设置红点）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 推送渠道投递失败从「后台一行日志」变成「设置齿轮红点 + 逐渠道失败原因 + 一键发送测试」，不再让用户对假配置无感知（T61）。

**Architecture:** 送达结果记账由调用方 `triggers._deliver` 写入 `triggers_state.json` 的 `delivery` 段（`_save_state` 落盘前并回盘上送达段，调度整本覆写与设置页 ack 两个写者互不踩）；失败经既有 `change.kinds:["push_status"]` 广播（零新增 WS 事件类型）；新增 `GET /api/push/status`、`POST /api/push/status/ack`、`POST /api/push/test` 三端点；前端新模块 `pushdot.js` 管红点，设置页通知区展示状态与测试按钮。

**Tech Stack:** FastAPI + SQLAlchemy async（后端）、原生 ES Modules 零构建（前端，ADR-007）、pytest + monkeypatch 假网关（测试）。

**Spec:** `docs/superpowers/specs/2026-12-11-notification-channel-health-design.md`

## Global Constraints

- 每个任务收尾必须全绿：`uv run pytest -q`（全量）+ `uv run ruff check src tests main.py scripts tools`（零告警，line-length 120）
- 禁止新增 WS 事件类型：只用 `{"type":"change","kinds":["push_status"]}`；旧客户端 `refreshChanged` 对未知 kind 忽略（web/js/live.js:36-59 已核实）
- `send_push`/`send_web_push` 的调用方只有 `triggers._deliver`、新测试端点、既有测试——返回值变更必须同步更新全部调用点
- i18n：`web/js/locales/zh-CN.js` 与 `en-US.js` 两表 key 与占位符完全一致（tests/test_i18n.py 钉死）；HTML 禁止内联 `<script>`（CSP，tests/test_local_mode_guard.py 钉死）
- 注释用中文；代码标识符英文；提交信息 `feat(notify): T61 …` 格式，结尾加 `Co-Authored-By: Claude Code <noreply@anthropic.com>`
- Python 3.10 兼容（`tuple[bool, str]` 内建泛型可用）
- 账本并发约定：`record_delivery`/`ack_delivery` 是 load→改→save 的同步块（无 await），单事件循环内原子；调度循环落账经改造后的 `_save_state` 保留盘上 `delivery` 段

## File Structure

| 动作 | 文件 | 职责 |
|---|---|---|
| 改 | `src/echo/services/push.py` | `send_push` 返回 `(ok, hint)`，hint 给得出路 |
| 改 | `src/echo/services/webpush.py` | `send_web_push` 返回 `(sent, total)`，区分「没订阅」与「投递失败」 |
| 改 | `src/echo/services/triggers.py` | `_save_state` 保 `delivery` 段；新增 `record_delivery`/`load_delivery`/`unread_delivery`/`ack_delivery`；`_deliver` 记账 + 失败广播 |
| 改 | `src/echo/api/routes/webpush.py` | 新增 status/ack/test 三端点 |
| 建 | `tests/test_delivery_status.py` | 账本读写、并发安全、_deliver 集成、端点往返、401 |
| 改 | `tests/test_push_channel.py` | 适配 tuple 返回 + 新增成功路径用例 |
| 改 | `tests/test_webpush.py` | 适配 (sent, total) 返回 |
| 建 | `web/js/ui/pushdot.js` | 红点拉取/熄灭两个导出 |
| 改 | `web/index.html`、`web/style.css` | 齿轮按钮内红点元素与定位 |
| 改 | `web/js/live.js` | `push_status` kind 分支 + RECONCILE_KINDS |
| 改 | `web/js/main.js` | boot 时拉一次红点状态 |
| 改 | `web/js/ui/settings.js` | 通知区逐渠道状态行 + 发送测试按钮 + 挂载即 ack |
| 改 | `web/js/locales/zh-CN.js`、`en-US.js` | 新增 i18n key（两表一致） |
| 改 | `TASKS.md` | T61 任务卡 |

---

### Task 1: `send_push` 返回 (ok, hint)

**Files:**
- Modify: `src/echo/services/push.py`（全文 49 行）
- Modify: `tests/test_push_channel.py:435-472`
- Test: `tests/test_push_channel.py`（新增用例）

**Interfaces:**
- Consumes: 无（首个后端任务）
- Produces: `send_push(cfg: PushCfg, title: str, body: str) -> tuple[bool, str]`——成功 `(True, "")`；失败 `(False, hint)`，hint 含可落地出路（4xx 提示「4xx 多为 bark_url/bark_key 不对…」），Task 4/5 直接消费该签名

- [ ] **Step 1: 更新既有断言 + 新增失败用例（先让它失败）**

`tests/test_push_channel.py` 中 `test_push_4xx_hint_points_at_config`（435-472 行）两处断言改为解包元组：

```python
    monkeypatch.setattr("echo.services.push.httpx.AsyncClient", FakeClient)
    with caplog.at_level("WARNING", logger="echo.push"):
        ok, hint = await send_push(cfg, "标题", "正文")
    assert ok is False and "4xx" in hint and "bark_url/bark_key" in hint
    assert "4xx" in caplog.text and "bark_url/bark_key" in caplog.text

    # 非 HTTP 错误(网络不通)不该给出配置指引
    class DeadClient(FakeClient):
        async def post(self, url, **kw):
            raise OSError("network unreachable")

    monkeypatch.setattr("echo.services.push.httpx.AsyncClient", DeadClient)
    caplog.clear()
    with caplog.at_level("WARNING", logger="echo.push"):
        ok, hint = await send_push(cfg, "标题", "正文")
    assert ok is False and "network unreachable" in hint and "4xx" not in hint
    assert "network unreachable" in caplog.text and "4xx" not in caplog.text
```

同文件末尾新增成功路径用例：

```python
async def test_push_success_returns_ok_tuple(monkeypatch):
    """200 时返回 (True, "") —— 送达账本(T61)靠它区分成功与失败."""
    import httpx

    from echo.config import PushCfg
    from echo.services.push import send_push

    cfg = PushCfg(provider="bark", bark_url="https://api.day.app", bark_key="real-key")

    class FakeClient:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kw):
            req = httpx.Request("POST", url)
            return httpx.Response(200, request=req)

    monkeypatch.setattr("echo.services.push.httpx.AsyncClient", FakeClient)
    ok, hint = await send_push(cfg, "标题", "正文")
    assert ok is True and hint == ""
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run pytest tests/test_push_channel.py -q`
Expected: FAIL（`is False` 断言对 tuple 报错 / 解包 TypeError）

- [ ] **Step 3: 实现 `send_push` tuple 返回**

`src/echo/services/push.py` 的 `send_push` 整体替换为：

```python
async def send_push(cfg: PushCfg, title: str, body: str) -> tuple[bool, str]:
    """推送网关: ntfy / bark, 触发器激活时把摘要推到手机.

    返回 (是否成功, 失败提示): 提示要给得出路, 供送达账本(T61)在设置页展示 ——
    否则用户对着假配置永远无感知。"""
    try:
        if cfg.provider == "ntfy" and cfg.ntfy_url and cfg.ntfy_topic:
            url = cfg.ntfy_url.rstrip("/")
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.post(f"{url}/{cfg.ntfy_topic}",
                                 content=body.encode("utf-8"),
                                 headers={"Title": _header_safe(title),
                                          "Tags": "sparkles"})
                r.raise_for_status()
            return True, ""
        if cfg.provider == "bark" and cfg.bark_url and cfg.bark_key:
            base = cfg.bark_url.rstrip("/")
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.post(f"{base}/push",
                                 json={"device_key": cfg.bark_key,
                                       "title": title, "body": body, "group": "echo"})
                r.raise_for_status()
            return True, ""
        return False, "推送方式已选但地址/key 未填全(设置 → 通知与推送)"
    except Exception as e:  # noqa: BLE001
        status = getattr(getattr(e, "response", None), "status_code", None)
        # 4xx 几乎总是配置问题(占位 url/key、设备 key 填错), 给出能落地的出路而不是
        # 让用户面对一句干巴巴的 400 —— 否则每条提醒都失败, 却没人知道去哪里修
        hint = (" —— 4xx 多为 bark_url/bark_key 不对: config.yaml push 段要填真实设备 key,"
                " 不能留示例占位值") if isinstance(status, int) and 400 <= status < 500 else ""
        log.warning("推送失败(%s): %s%s", cfg.provider, e, hint)
        return False, f"{type(e).__name__}: {e}{hint}"
```

- [ ] **Step 4: 跑本文件测试确认通过**

Run: `uv run pytest tests/test_push_channel.py -q`
Expected: PASS（本文件全绿）

- [ ] **Step 5: 受影响面门槛 + 提交**

已核实 `send_push` 的调用方只有 `triggers._deliver`（Task 4 适配）与测试；`test_webpush.py` 不引用它。

Run: `uv run pytest tests/test_push_channel.py tests/test_proactivity.py -q && uv run ruff check src tests`
Expected: PASS（`_deliver` 此刻返回值未消费元组，`test_proactivity.py` 不受影响）

```bash
git add src/echo/services/push.py tests/test_push_channel.py
git commit -m "feat(notify): T61 send_push 返回 (ok, hint) —— 失败提示给得出路供送达账本展示

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: `send_web_push` 返回 (sent, total)

**Files:**
- Modify: `src/echo/services/webpush.py:101-138`
- Modify: `tests/test_webpush.py:84-97, 117-121, 130, 184-185`

**Interfaces:**
- Consumes: 无
- Produces: `send_web_push(cfg, store, title, body, url="/index.html", tag="") -> tuple[int, int]`——`(成功条数, 尝试的订阅总数)`；未启用 `(0, 0)`；依赖未装 `(0, len(subs))`。Task 4/5 据此区分 `total==0`（未订阅，不算故障）

- [ ] **Step 1: 更新既有断言**

`tests/test_webpush.py`：
- 84-86 行 fake 的返回值：`return 1` → `return 1, 1`
- 117-121 行：

```python
        sent, total = await wp.send_web_push(cfg, store, "Echo", "早报")
    finally:
        wp._push_one = orig
    assert (sent, total) == (1, 2)
    assert list(store.all()) == ["https://push.example.com/alive"]  # 死订阅已清理
```

- 128-130 行：

```python
    # enabled=False 直接返回 (0, 0), 不碰网络(_push_one 未被调用即可由返回值推断)
    import asyncio
    assert asyncio.run(wp.send_web_push(cfg, store, "t", "b")) == (0, 0)
```

- 184-185 行：

```python
        sent, total = await wp.send_web_push(cfg, store, "早安", "今天有两件事, 先喂猫")
        assert (sent, total) == (1, 1)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run pytest tests/test_webpush.py -q`
Expected: FAIL（int 不可解包 / 相等断言失败）

- [ ] **Step 3: 实现**

`src/echo/services/webpush.py` 的 `send_web_push` 替换为（顺带把 `store.all()` 收敛为一次取用）：

```python
async def send_web_push(cfg: Config, store: SubscriptionStore,
                        title: str, body: str, url: str = "/index.html",
                        tag: str = "") -> tuple[int, int]:
    """投递到所有订阅, 返回 (成功条数, 尝试的订阅总数); 死订阅(404/410)自动移除.

    total=0 表示还没有任何浏览器订阅 —— 对送达账本(T61)这是"未配置"不是故障;
    依赖未装但有订阅则算失败路径, 让账本把"开了开关却送不出去"亮出来。"""
    wp = getattr(cfg, "webpush", None)
    if not wp or not wp.enabled or not wp.public_key or not wp.private_key:
        return 0, 0
    try:
        from pywebpush import WebPushException  # 延迟导入: 可选依赖, 未安装则整段跳过
    except ImportError:
        log.debug("pywebpush 未安装, 跳过 Web Push(可选组 echo-brain[webpush])")
        return 0, len(store.all())

    # tag 相同的通知在系统托盘里会互相顶掉。以前不带 tag → 落到 sw.js 的兜底 "echo",
    # 于是离线期间后一条提醒会把还没看的上一条直接吃掉一条不剩。
    # 默认按标题去重: 同一件事反复提醒只留最新一条, 不同事项各自并存。
    payload = json.dumps({"title": title, "body": body, "url": url,
                          "tag": tag or title}, ensure_ascii=False)
    subs = store.all()
    sent, dead = 0, []
    for endpoint, sub in subs.items():
        info = {"endpoint": endpoint, "keys": {"p256dh": sub.get("p256dh", ""),
                                               "auth": sub.get("auth", "")}}
        try:
            await asyncio.to_thread(_push_one, info, payload,
                                    wp.private_key, {"sub": wp.subject})
            sent += 1
        except WebPushException as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status in _PYGONE_CODES:
                dead.append(endpoint)
            else:
                log.warning("Web Push 投递失败(%s…): %s", endpoint[:48], e)
        except Exception as e:  # noqa: BLE001  单订阅故障不影响其它
            log.warning("Web Push 投递异常(%s…): %s", endpoint[:48], e)
    for endpoint in dead:
        store.remove(endpoint)
        log.info("清理失效订阅: %s…", endpoint[:48])
    return sent, len(subs)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `uv run pytest tests/test_webpush.py -q`
Expected: PASS。注意 `test_deliver_pushes_only_when_all_offline`（76-97 行）走的是 monkeypatch 过的 fake，已在 Step 1 适配。

- [ ] **Step 5: 受影响面门槛 + 提交**

Run: `uv run pytest tests/test_webpush.py tests/test_proactivity.py -q && uv run ruff check src tests`
Expected: PASS

```bash
git add src/echo/services/webpush.py tests/test_webpush.py
git commit -m "feat(notify): T61 send_web_push 返回 (sent, total) —— 区分未订阅与投递失败

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: 送达账本读写 + `_save_state` 并发安全

**Files:**
- Modify: `src/echo/services/triggers.py`（`_save_state` 108-110 行后改造；`OVERDUE_NAG_DAYS` 前插入账本函数段）
- Test: `tests/test_delivery_status.py`（新建）

**Interfaces:**
- Consumes: 既有 `_load_state`/`_save_state`/`atomic_write_text`；`cfg.storage.data_dir`（与调度循环 data_dir 同源，api/state.py:19 已核实）
- Produces（Task 4/5 与前端端点直接消费）:
  - `DELIVERY_KEY = "delivery"`
  - `record_delivery(cfg: Config, channel: str, *, result: str, hint: str = "", read: bool = False) -> None`
  - `load_delivery(cfg: Config) -> dict`
  - `unread_delivery(cfg: Config) -> bool`（任一渠道 `result=="fail" and not read`）
  - `ack_delivery(cfg: Config) -> None`（全部置 `read=True`）

- [ ] **Step 1: 写失败测试**

新建 `tests/test_delivery_status.py`：

```python
"""送达账本(T61): 渠道投递结果记账/已读/并发安全 —— 假网关不触网."""
from pathlib import Path

from conftest import make_test_cfg


def test_record_ack_unread_roundtrip(tmp_path):
    """fail 未读 → unread True; ack → 已读熄灯; 成功覆盖 → 直接 unread False."""
    from echo.services.triggers import (
        ack_delivery,
        load_delivery,
        record_delivery,
        unread_delivery,
    )

    cfg = make_test_cfg(tmp_path)
    assert load_delivery(cfg) == {} and unread_delivery(cfg) is False
    record_delivery(cfg, "push", result="fail", hint="4xx 多为 key 不对")
    d = load_delivery(cfg)
    assert d["push"]["result"] == "fail" and d["push"]["read"] is False
    assert unread_delivery(cfg) is True
    ack_delivery(cfg)
    assert load_delivery(cfg)["push"]["read"] is True and unread_delivery(cfg) is False
    record_delivery(cfg, "push", result="ok")
    assert unread_delivery(cfg) is False


def test_save_state_preserves_delivery_section(tmp_path):
    """调度整本覆写与送达记账各写各的段(生产里是同一个文件): 谁也不能抹掉对方的账.

    场景: 设置页 ack 之后, 调度循环拿着内存账(没有 delivery 键)落账,
    已读标记必须幸存; 反向亦然。"""
    from echo.services.triggers import (
        _load_state,
        _save_state,
        load_delivery,
        record_delivery,
        unread_delivery,
    )

    cfg = make_test_cfg(tmp_path)
    Path(cfg.storage.data_dir).mkdir(parents=True, exist_ok=True)
    state_path = Path(cfg.storage.data_dir) / "triggers_state.json"
    _save_state(state_path, {"task_due": {"t1": {"due": "2026-12-11 11:13"}}})
    record_delivery(cfg, "push", result="fail", hint="x")
    # 调度循环的内存账不含 delivery 键, 整本覆写 → 盘上送达账本必须幸存
    _save_state(state_path,
                {"task_due": {"t1": {"due": "2026-12-11 11:13", "overdue_date": "2026-12-11"}}})
    d = load_delivery(cfg)
    assert d["push"]["result"] == "fail" and unread_delivery(cfg) is True
    assert _load_state(state_path)["task_due"]["t1"]["overdue_date"] == "2026-12-11"
```

文件顶部 import 区补 `import pytest` 若需要（本文件无 async 用例可不需要）。

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run pytest tests/test_delivery_status.py -q`
Expected: FAIL（`cannot import name 'record_delivery'`）

- [ ] **Step 3: 实现**

`src/echo/services/triggers.py`：

(a) `_save_state`（108-110 行）替换为：

```python
def _save_state(path: Path, state: dict) -> None:
    """原子替换: 直接覆盖写若遇崩溃/断电会留下半截 JSON, 下次启动账本即报废.

    落盘前把盘上 delivery 段(T61)并回来: 调度循环的内存账不认领送达账本,
    整本覆写不能把设置页刚 ack 的已读标记抹掉。"""
    disk = _load_state(path)
    if DELIVERY_KEY in disk:
        state[DELIVERY_KEY] = disk[DELIVERY_KEY]
    atomic_write_text(path, json.dumps(state, ensure_ascii=False, indent=1))
```

(b) `OVERDUE_NAG_DAYS` 定义（263 行）之前插入账本段：

```python
# ---- 送达账本(T61): 渠道健康可见 --------------------------------------
# 只由下面四个函数读写; 调度内存账不持有它(见 _save_state)。
DELIVERY_KEY = "delivery"


def _delivery_path(cfg: Config) -> Path:
    return Path(cfg.storage.data_dir) / "triggers_state.json"


def load_delivery(cfg: Config) -> dict:
    """读送达账本: {channel: {result, at, hint, read}}; 无记录返回 {}."""
    return _load_state(_delivery_path(cfg)).get(DELIVERY_KEY, {})


def unread_delivery(cfg: Config) -> bool:
    """红点亮条件: 任一渠道 fail 且未被查看."""
    return any(isinstance(v, dict) and v.get("result") == "fail" and not v.get("read")
               for v in load_delivery(cfg).values())


def record_delivery(cfg: Config, channel: str, *, result: str,
                    hint: str = "", read: bool = False) -> None:
    """记一笔送达结果. load→改→save 全程无 await: 单事件循环内天然原子,
    与调度落账/设置页 ack 三个写者互不踩(各写各的段, 见 _save_state)."""
    path = _delivery_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)   # atomic_write_text 不建父目录(fsio.py)
    state = _load_state(path)
    rec = state.get(DELIVERY_KEY)
    if not isinstance(rec, dict):
        rec = {}
    rec[channel] = {"result": result, "at": f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}",
                    "hint": hint, "read": read}
    state[DELIVERY_KEY] = rec
    _save_state(path, state)


def ack_delivery(cfg: Config) -> None:
    """查看即已读: 全部渠道置 read=True(设置页通知区挂载时调用)."""
    path = _delivery_path(cfg)
    state = _load_state(path)
    rec = state.get(DELIVERY_KEY)
    if not isinstance(rec, dict):
        return
    for v in rec.values():
        if isinstance(v, dict):
            v["read"] = True
    _save_state(path, state)
```

注意：`record_delivery` 已自带 `path.parent.mkdir`（`atomic_write_text` 不建父目录，fsio.py:13-22 已核实）；`ack_delivery` 只会写已存在的文件，无需 mkdir。

- [ ] **Step 4: 跑测试确认通过**

Run: `uv run pytest tests/test_delivery_status.py tests/test_proactivity.py -q`
Expected: PASS（`_save_state` 改造不影响既有调度账）

- [ ] **Step 5: 提交**

Run: `uv run ruff check src tests`
```bash
git add src/echo/services/triggers.py tests/test_delivery_status.py
git commit -m "feat(notify): T61 送达账本读写 —— record/load/unread/ack + _save_state 保 delivery 段

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: `_deliver` 记账 + 失败广播

**Files:**
- Modify: `src/echo/services/triggers.py`（`_deliver` 193-211 行）
- Test: `tests/test_delivery_status.py`（追加）

**Interfaces:**
- Consumes: Task 1 的 `send_push -> tuple[bool, str]`、Task 2 的 `send_web_push -> tuple[int, int]`、Task 3 的 `record_delivery`
- Produces: `_deliver` 签名不变（调用方零改动）；行为——push 仅在 `provider != "none"` 时记账；webpush 仅在 `enabled and online==0` 时记账，`total==0` 记 `none`；任一渠道 fail 且 `hub is not None` 时广播 `{"type":"change","kinds":["push_status"]}`

- [ ] **Step 1: 追加失败测试**

`tests/test_delivery_status.py` 追加（fixture 本地自建——`trig_env` 是 test_proactivity.py 的模块局部 fixture，跨文件不可见，照抄其形态：test_proactivity.py:79-85；顶部 import 与 Task 3 已有的合并，`make_test_cfg` 勿重复 import）：

```python
import datetime as dt

import pytest

from conftest import FakeGateway, make_test_cfg


@pytest.fixture
async def trig_env(tmp_path, db):
    """与 test_proactivity.py:79-85 同款: (cfg, gw, db, state, state_path)."""
    cfg = make_test_cfg(tmp_path)
    gw = FakeGateway(cfg)
    state: dict = {}
    state_path = tmp_path / "st.json"
    return cfg, gw, db, state, state_path


async def test_scan_task_due_records_push_failure_and_broadcasts(trig_env, monkeypatch):
    """后台投递失败 → 账本 fail 未读 + change(push_status) 广播; 成功覆盖为 ok 熄灯."""
    from echo.config import PushCfg
    from echo.services import triggers
    from echo.services.tasks import TaskService


    cfg, gw, db, state, state_path = trig_env
    cfg.push = PushCfg(provider="bark", bark_url="https://api.day.app", bark_key="k")
    calls, broadcasts = [], []

    async def fail_push(cfg_, title, body):
        calls.append(title)
        return False, "4xx 多为 key 不对"

    class Hub:
        count = 1

        async def broadcast(self, ev):
            broadcasts.append(ev)

    monkeypatch.setattr(triggers, "send_push", fail_push)
    n = dt.datetime.now()
    await TaskService(db).create("发布新的代码", due_at=n - dt.timedelta(minutes=2))
    await triggers.scan_task_due(cfg, gw, db, state, state_path, Hub(), n)
    d = triggers.load_delivery(cfg)
    assert calls and d["push"]["result"] == "fail" and d["push"]["read"] is False
    assert triggers.unread_delivery(cfg) is True
    assert any(ev.get("kinds") == ["push_status"] for ev in broadcasts)

    # 重新武装(state 清空模拟改期)后投递成功: 覆盖为 ok, 红点自灭
    async def ok_push(cfg_, title, body):
        return True, ""

    monkeypatch.setattr(triggers, "send_push", ok_push)
    state.clear()
    await triggers.scan_task_due(cfg, gw, db, state, state_path, Hub(), n)
    assert triggers.load_delivery(cfg)["push"]["result"] == "ok"
    assert triggers.unread_delivery(cfg) is False


async def test_deliver_skips_ledger_when_push_disabled(tmp_path):
    """provider=none: 不记账不亮灯 —— 未配置渠道不算故障(spec §5)."""
    from echo.services import triggers

    cfg = make_test_cfg(tmp_path)
    assert cfg.push.provider == "none"
    await triggers._deliver(cfg, None, "内容", name="trigger", level="p1",
                            reason="r", title="Echo")
    assert triggers.load_delivery(cfg) == {}
```

注意：第二个用例里 `cfg.webpush.enabled` 默认 False，webpush 分支不进——正好隔离出「push 未配置即零记账」。

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run pytest tests/test_delivery_status.py -q`
Expected: 新增两用例 FAIL（无记账行为）

- [ ] **Step 3: 实现 `_deliver`**

`src/echo/services/triggers.py` 的 `_deliver`（193-211 行）替换为：

```python
async def _deliver(cfg: Config, hub, reply: str, *, name: str, level: str,
                   reason: str, title: str) -> None:
    """送达 = WS 广播(客户端弹原生通知/气泡) + 可选 ntfy/bark 转发 + Web Push 兜底(T21).
    T61: 每条渠道的投递结果进送达账本(失败亮设置红点), 失败经 change 广播让在线端立即刷新."""
    ev_type = "task_due" if name == "task_due" else "trigger"
    if hub is not None:
        await hub.broadcast({"type": ev_type, "name": name, "content": reply[:500],
                             "level": level, "reason": reason})
    failed = False
    if cfg.push.provider != "none":
        ok, hint = await send_push(cfg.push, title, reply[:200])
        record_delivery(cfg, "push", result="ok" if ok else "fail",
                        hint="" if ok else hint)
        failed = failed or not ok
    # T21 兜底: 没有任何在线客户端才走浏览器 Web Push——在线时 WS 已实时送达,
    # 再推系统通知就是双重打扰(与 ADR-009 同一哲学: 打扰要有预算)。
    online = hub.count if hub is not None else 0
    wp = getattr(cfg, "webpush", None)
    if wp is not None and wp.enabled and online == 0:
        from .webpush import send_web_push, store_for
        sent, total = await send_web_push(cfg, store_for(cfg), title, reply[:200],
                                          url="/index.html#work")
        if total == 0:   # 还没订阅过任何浏览器: 是"未配置"不是故障, 不亮红点
            record_delivery(cfg, "webpush", result="none")
        else:
            ok = sent == total
            record_delivery(cfg, "webpush", result="ok" if ok else "fail",
                            hint="" if ok else f"{total - sent}/{total} 条投递失败(详情见后端日志)")
            failed = failed or not ok
    if failed and hub is not None:
        # 复用 change.kinds(零新增事件类型); 旧客户端 refreshChanged 对未知 kind 无分支即忽略
        await hub.broadcast({"type": "change", "kinds": ["push_status"]})
```

- [ ] **Step 4: 跑受影响面确认通过**

Run: `uv run pytest tests/test_delivery_status.py tests/test_proactivity.py tests/test_webpush.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

Run: `uv run ruff check src tests`
```bash
git add src/echo/services/triggers.py tests/test_delivery_status.py
git commit -m "feat(notify): T61 _deliver 记账 + 失败经 change(push_status) 广播

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: 三个 API 端点（status / ack / test）

**Files:**
- Modify: `src/echo/api/routes/webpush.py`
- Test: `tests/test_delivery_status.py`（追加）

**Interfaces:**
- Consumes: Task 3 的 `load_delivery`/`unread_delivery`/`ack_delivery`/`record_delivery`、Task 1/2 的投递函数、既有 `store_for`；路由挂在 `/api` 树（app.py:184 `dependencies=[Depends(require_auth)]`，鉴权白拿）
- Produces（前端 Task 6/7 消费）:
  - `GET /api/push/status` → `{"push": dict|null, "webpush": dict|null, "unread": bool}`
  - `POST /api/push/status/ack` → `{"ok": true}`
  - `POST /api/push/test` body `{"channel": "push"|"webpush"}` → 成功 `{"ok": true, ...}` / 失败 `{"ok": false, "hint"|"error": str}`；测试记账一律 `read=True`（用户在场）

- [ ] **Step 1: 追加失败测试**

`tests/test_delivery_status.py` 文件顶部 import 区补（与既有 `from pathlib import Path`、`from conftest import ...` 合并）：

```python
import datetime as dt
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import FakeGateway, make_test_cfg
from echo.api import create_app
from echo.api import state as api_state
from echo.config import PushCfg
```

随后追加三个用例。roundtrip 用自建 app 形式——`client` fixture 摸不到 cfg，而 `/push/test` 的 push 渠道要求 `provider != "none"` 才会走投递，所以要在建 app 前预设 `cfg.push`：

```python
def _make_client(tmp_path, monkeypatch):
    """自建 app 骨架(test_api.py:38-49 同款): 需要预设 push 配置时用它."""
    cfg = make_test_cfg(tmp_path)
    cfg.push = PushCfg(provider="bark", bark_url="https://api.day.app", bark_key="k")
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
    return TestClient(create_app(cfg))


def test_push_status_endpoints_roundtrip(tmp_path, monkeypatch):
    """状态查询/ack/测试往返: 测试路径的失败不亮红点(用户在场已亲眼看到)."""
    with _make_client(tmp_path, monkeypatch) as c:
        assert c.get("/api/push/status").json() == {"push": None, "webpush": None, "unread": False}

        async def fail_push(cfg, title, body):
            return False, "4xx 多为 key 不对"

        monkeypatch.setattr("echo.api.routes.webpush.send_push", fail_push)
        r = c.post("/api/push/test", json={"channel": "push"}).json()
        assert r["ok"] is False and "4xx" in r["hint"]
        s = c.get("/api/push/status").json()
        assert s["push"]["result"] == "fail" and s["push"]["read"] is True
        assert s["unread"] is False

        async def ok_push(cfg, title, body):
            return True, ""

        monkeypatch.setattr("echo.api.routes.webpush.send_push", ok_push)
        assert c.post("/api/push/test", json={"channel": "push"}).json()["ok"] is True
        assert c.get("/api/push/status").json()["push"]["result"] == "ok"
        assert c.post("/api/push/status/ack").json() == {"ok": True}
        assert c.post("/api/push/test", json={"channel": "nope"}).json()["ok"] is False


def test_push_test_webpush_no_subscription(tmp_path, monkeypatch):
    """webpush 测试: 没有任何订阅时给出可落地的指引, 不算投递成功.

    默认 cfg(webpush.enabled=False) → send_web_push 返回 (0,0) → 引导去订阅."""
    with _make_client(tmp_path, monkeypatch) as c:
        r = c.post("/api/push/test", json={"channel": "webpush"}).json()
    assert r["ok"] is False and "订阅" in r["error"]


def test_push_status_requires_token(tmp_path, monkeypatch):
    """三端点挂在 /api 鉴权树内: 无 token 一律 401(test_api.py:38-49 同款)."""
    cfg = make_test_cfg(tmp_path)
    cfg.push = PushCfg(provider="bark", bark_url="https://api.day.app", bark_key="k")
    cfg.auth.tokens = ["secret-token"]
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
    with TestClient(create_app(cfg)) as c:
        assert c.get("/api/push/status").status_code == 401
        assert c.get("/api/push/status",
                     headers={"Authorization": "Bearer secret-token"}).status_code == 200
        assert c.post("/api/push/test", json={"channel": "push"}).status_code == 401
```

（webpush「订阅存在但部分失败」的用例已由 Task 2 的 `send_web_push` 单测与 Task 4 的 `_deliver` 集成覆盖，端点层不重复造。`import datetime as dt` 在 Task 4 的测试已用到，此处合并进顶部 import。）

- [ ] **Step 2: 跑测试确认失败**

Run: `uv run pytest tests/test_delivery_status.py -q`
Expected: FAIL（404，端点不存在）

- [ ] **Step 3: 实现端点**

`src/echo/api/routes/webpush.py` 顶部 import 区改为：

```python
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from ...services.ingest import host_allowed
from ...services.push import send_push
from ...services.triggers import (
    ack_delivery,
    load_delivery,
    record_delivery,
    unread_delivery,
)
from ...services.webpush import generate_vapid_keys, send_web_push, store_for
from ..deps import get_state
from ..state import AppState
```

文件末尾追加：

```python
@router.get("/push/status")
async def push_status(st: AppState = Depends(get_state)):
    """送达账本(T61): 各渠道最近一次投递结果; unread=有失败未被查看(前端齿轮红点)."""
    d = load_delivery(st.cfg)
    return {"push": d.get("push"), "webpush": d.get("webpush"),
            "unread": unread_delivery(st.cfg)}


@router.post("/push/status/ack")
async def push_status_ack(st: AppState = Depends(get_state)):
    """查看即已读: 打开设置页通知区即调用, 红点熄灭(下次失败再亮)."""
    ack_delivery(st.cfg)
    return {"ok": True}


class TestBody(BaseModel):
    channel: str   # "push" | "webpush"


@router.post("/push/test")
async def push_test(body: TestBody, st: AppState = Depends(get_state)):
    """真实路径直测(T61): 不过预算门、不落 inbox —— 用户主动动作, 测的就是"这条路现在通不通".

    投递结果照常记账且 read=True: 用户当场已亲眼看到结果, 不该再亮红点。"""
    title = "Echo · 测试提醒"
    content = "这是一条测试提醒: 你看到它, 说明这条渠道是通的。"
    if body.channel == "push":
        if st.cfg.push.provider == "none":
            return {"ok": False, "error": "手机推送未配置(设置 → 通知与推送)"}
        ok, hint = await send_push(st.cfg.push, title, content)
        record_delivery(st.cfg, "push", result="ok" if ok else "fail",
                        hint=hint, read=True)
        return {"ok": ok, **({} if ok else {"hint": hint})}
    if body.channel == "webpush":
        sent, total = await send_web_push(st.cfg, store_for(st.cfg), title, content,
                                          tag=f"测试提醒 {__import__('datetime').datetime.now():%H:%M:%S}")
        if total == 0:
            return {"ok": False,
                    "error": "还没有任何浏览器订阅: 到目标浏览器 设置 → 通知与推送 开启一次"}
        ok = sent == total
        record_delivery(st.cfg, "webpush", result="ok" if ok else "fail",
                        hint="" if ok else f"{total - sent}/{total} 条投递失败",
                        read=True)
        return {"ok": ok, "sent": sent, "total": total}
    return {"ok": False, "error": f"未知渠道: {body.channel}"}
```

（风格说明：`__import__('datetime')` 不符合项目习惯——改为在文件顶部 `import datetime as dt`，tag 写 `f"测试提醒 {dt.datetime.now():%H:%M:%S}"`。）

- [ ] **Step 4: 跑测试确认通过**

Run: `uv run pytest tests/test_delivery_status.py tests/test_api.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

Run: `uv run ruff check src tests`
```bash
git add src/echo/api/routes/webpush.py tests/test_delivery_status.py
git commit -m "feat(notify): T61 送达状态三端点 —— GET status / POST ack / POST test

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 6: 前端红点（pushdot 模块 + 齿轮 + live 分支 + boot）

**Files:**
- Create: `web/js/ui/pushdot.js`
- Modify: `web/index.html:192`
- Modify: `web/style.css`（`.tab .tab-dot` 1469-1470 行之后）
- Modify: `web/js/live.js`
- Modify: `web/js/main.js:7, 326`

**Interfaces:**
- Consumes: Task 5 的 `GET /api/push/status`（`unread` 布尔）、`POST /api/push/status/ack`；既有 `api()`/`$`；`change.kinds` 里的 `push_status`（Task 4 广播）
- Produces: `refreshPushDot()`（拉状态并切换 `#settings-dot`）、`ackPushDot()`（ack 并立即熄点）——Task 7 的 settings.js 消费 `ackPushDot`

- [ ] **Step 1: 新建 `web/js/ui/pushdot.js`**

```js
/* 送达账本红点(T61): 渠道投递失败且未被查看 → 设置齿轮亮红点, 引导去通知区处理.
   刷新时机: boot 一次(main.js) + WS change(push_status)(live.js) + 断线重连对账(reconcile).
   查看即已读: 设置页通知区挂载时调 ackPushDot() —— 与提醒页未读点同一交互心智. */
import { api } from "../api.js";
import { $ } from "../dom.js";

export async function refreshPushDot() {
  const dot = $("#settings-dot");
  if (!dot) return;
  try {
    const r = await api("/push/status").then((x) => x.json());
    dot.hidden = !r.unread;
  } catch {
    dot.hidden = true;   // 后端不在: 不亮点误导
  }
}

export function ackPushDot() {
  api("/push/status/ack", { method: "POST" })
    .then(() => { const d = $("#settings-dot"); if (d) d.hidden = true; })
    .catch(() => {});
}
```

- [ ] **Step 2: 齿轮按钮加红点元素**

`web/index.html:192` 改为：

```html
      <button id="btn-settings" class="icon-btn" title="打开设置"><svg class="ic"><use href="#i-gear"/></svg><span class="tab-dot" id="settings-dot" hidden></span></button>
```

`web/style.css` 在 1470 行 `.tab .tab-dot[hidden]` 规则之后追加（若 `.icon-btn` 已有 `position` 规则则只补 dot 定位行）：

```css
.icon-btn { position: relative; }
.icon-btn .tab-dot { top: 4px; right: 2px; left: auto; }
```

- [ ] **Step 3: live.js 分支与对账清单**

`web/js/live.js` import 区加：

```js
import { refreshPushDot } from "./ui/pushdot.js";
```

`refreshChanged`（36-59 行）末尾加分支：

```js
  if (set.has("push_status")) gated("push_dot", refreshPushDot);
```

64 行 `RECONCILE_KINDS` 改为：

```js
const RECONCILE_KINDS = ["sessions", "tasks", "events", "memories", "reminders", "push_status"];
```

依赖方向核查：pushdot.js 只 import api/dom；live.js → pushdot.js、push.js → live.js 不成环（pushdot 不回 import 二者）。无内联脚本，CSP 合规。

- [ ] **Step 4: boot 拉一次**

`web/js/main.js` import 区（第 18 行附近）加：

```js
import { refreshPushDot } from "./ui/pushdot.js";
```

`boot()` 326 行改为：

```js
  pingHealth(); loadSessions(); refreshReminders(); refreshPushDot();   // 齿轮红点先对一次账(T61)
```

- [ ] **Step 5: 验证 + 提交**

前端零构建无自动化 UI 测试，走两道既有守卫 + 手工：

Run: `uv run pytest tests/test_i18n.py tests/test_local_mode_guard.py -q`
Expected: PASS

手工（浏览器开 `http://127.0.0.1:8317`）：DevTools console 执行 `fetch('/api/push/status').then(r=>r.json()).then(console.log)` 确认端点通；后端用 `record_delivery` 造一条 fail（临时 `uv run python -c` 脚本，写入 data/triggers_state.json）→ 刷新页面齿轮红点出现 → POST ack 后刷新红点消失。

```bash
git add web/js/ui/pushdot.js web/index.html web/style.css web/js/live.js web/js/main.js
git commit -m "feat(notify): T61 设置齿轮送达红点 —— boot/WS/重连三处刷新, 查看即已读

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 7: 设置页状态行 + 发送测试按钮 + i18n 双表

**Files:**
- Modify: `web/js/ui/settings.js`（notifySection mount 315-407 行；import 区）
- Modify: `web/js/locales/zh-CN.js`、`web/js/locales/en-US.js`（`push.*` / `settings.push.*` 段，zh 约 652-662 与 739-755 行附近）

**Interfaces:**
- Consumes: Task 5 三端点、Task 6 的 `ackPushDot`、既有 `withBusy`/`toast`/`esc`/`fmtRel`/`api`/`t`
- Produces: 无下游消费（叶子 UI）

- [ ] **Step 1: i18n 两表先加 key（TDD：test_i18n.py 钉一致性）**

`web/js/locales/zh-CN.js` 在 `settings.push.forwardHint`（约 753 行）附近追加：

```js
  "settings.push.loading": "送达状态: 读取中…",
  "settings.push.lastOk": "上次送达成功",
  "settings.push.lastFail": "上次送达失败",
  "settings.push.lastNone": "还没有浏览器订阅(到目标浏览器开启一次)",
  "settings.push.noRecord": "尚无投递记录(配置好后, 到点的提醒会在这里记一笔)",
```

`push.*` 段（约 662 行 `push.reasonPrefix` 之后）追加：

```js
  "push.test": "发送测试",
  "push.testing": "发送中…",
  "push.testOk": "✓ 测试已发出: 这条渠道是通的",
  "push.testFail": "发送失败",
```

`web/js/locales/en-US.js` 对应位置加**同名 key**（值如下，key 一字不差）：

```js
  "settings.push.loading": "Delivery status: loading…",
  "settings.push.lastOk": "Last delivery OK",
  "settings.push.lastFail": "Last delivery failed",
  "settings.push.lastNone": "No browser subscribed yet (enable it once in the target browser)",
  "settings.push.noRecord": "No delivery record yet (due reminders will log here once configured)",
  "push.test": "Send test",
  "push.testing": "Sending…",
  "push.testOk": "✓ Test sent: this channel works",
  "push.testFail": "Send failed",
```

Run: `uv run pytest tests/test_i18n.py -q` —— 先在两个 js 都加完后跑，Expected: PASS（不加或只加一边则 FAIL，这就是本步的"失败态"）。

- [ ] **Step 2: notifySection 加状态行与测试按钮**

`web/js/ui/settings.js`：
- import 区加 `import { ackPushDot } from "./pushdot.js";`；确认 dom import 列表含 `fmtRel`（reminders.js:6 同款用法），缺则补。
- mount() 模板串里，「手机推送」块 `forwardHint`（337 行）之后插：

```html
        <div class="muted tiny" id="push-status-line">${t("settings.push.loading")}</div>
        <div class="pet-act-ops"><button id="btn-push-test" class="btn ghost tiny">${t("push.test")}</button></div>
```

「webpush 服务端」块 `btn-vapid-generate` 那组 ops（348-351 行）之后插：

```html
        <div class="muted tiny" id="webpush-status-line">${t("settings.push.loading")}</div>
        <div class="pet-act-ops"><button id="btn-webpush-test" class="btn ghost tiny">${t("push.test")}</button></div>
```

- mount() 事件接线区（`$("#btn-vapid-generate").onclick = ...` 块之后、`btn-save-config` 之前）加：

```js
    // 送达状态(T61): 打开通知区即视为已读(齿轮红点熄灭), 再拉最近投递结果逐渠道展示
    ackPushDot();
    const fillStatus = (id, rec) => {
      const el = $(id);
      if (!el) return;
      if (!rec) { el.textContent = t("settings.push.noRecord"); return; }
      // 账本时间戳是 "YYYY-MM-DD HH:MM:SS"(空格分隔), new Date 解析前规范成 "T" 分隔
      const when = fmtRel(String(rec.at).replace(" ", "T"));
      if (rec.result === "ok") el.textContent = `✓ ${t("settings.push.lastOk")} · ${when}`;
      else if (rec.result === "none") el.textContent = t("settings.push.lastNone");
      else el.innerHTML = `✗ ${esc(t("settings.push.lastFail"))} · ${esc(when)}` +
        (rec.hint ? `<br>${esc(rec.hint)}` : "");
    };
    api("/push/status").then((r) => r.json()).then((s) => {
      fillStatus("#push-status-line", s.push);
      fillStatus("#webpush-status-line", s.webpush);
    }).catch(() => {});
    $("#btn-push-test").onclick = withBusy($("#btn-push-test"), async () => {
      const r = await api("/push/test",
        { method: "POST", body: JSON.stringify({ channel: "push" }) }).then((x) => x.json());
      if (r.ok) toast(t("push.testOk"), "ok");
      else toast(`✗ ${r.hint || r.error || t("push.testFail")}`, "no");
    }, t("push.testing"));
    $("#btn-webpush-test").onclick = withBusy($("#btn-webpush-test"), async () => {
      const r = await api("/push/test",
        { method: "POST", body: JSON.stringify({ channel: "webpush" }) }).then((x) => x.json());
      if (r.ok) toast(t("push.testOk"), "ok");
      else if (r.error) toast(`✗ ${r.error}`, "no");
      else toast(`✗ ${t("push.testFail")} (${r.sent}/${r.total})`, "no");
    }, t("push.testing"));
```

- [ ] **Step 3: 守卫测试 + 手工验收**

Run: `uv run pytest tests/test_i18n.py tests/test_local_mode_guard.py -q && uv run ruff check src tests`
Expected: PASS

手工验收链（spec §6 清单，用你本机实例）：
1. 设置 → 通知与推送：手机推送选 Bark，故意填占位 key → 保存
2. 聊天里建一条 1 分钟后的待办 → 到点后：齿轮红点亮
3. 打开通知区：红点熄灭，「上次送达失败」+ hint 可见
4. 填真实 key → 点「发送测试」→ toast 成功、手机「叮」一声、状态行变「上次送达成功」
5. webpush 同链路：生成密钥 → 本浏览器开启 → 发送测试 → toast 成功

- [ ] **Step 4: 提交**

```bash
git add web/js/ui/settings.js web/js/locales/zh-CN.js web/js/locales/en-US.js
git commit -m "feat(notify): T61 设置页送达状态与发送测试 —— 逐渠道可见, 挂载即已读

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 8: TASKS.md 卡 + 全量门槛

**Files:**
- Modify: `TASKS.md`（T60 卡之后，约 150 行处）

**Interfaces:** 无代码接口；收尾门槛。

- [ ] **Step 1: 写 T61 任务卡**

TASKS.md 在 T60 条目之后追加：

```markdown
- [ ] **T61 通知渠道健康：送达记账 + 发送测试 + 设置红点**
  起因：真实案例——bark 填了占位 key 每次投递 4xx，失败只在后台控制台留一行日志，用户长期无感知；webpush 未配置；到点时刻无在线 WS 客户端 → 提醒只落库「Echo 提醒」，实时送达全哑火（详见 docs/superpowers/specs/2026-12-11-notification-channel-health-design.md）。
  落地：`send_push` 返回 (ok, hint)、`send_web_push` 返回 (sent, total)；`triggers._deliver` 记账进 triggers_state.json `delivery` 段（`_save_state` 落盘前并回盘上送达段，调度整本覆写不抹已读标记）；失败经 `change.kinds:["push_status"]` 广播（零新增 WS 事件类型）；新端点 `GET /api/push/status`、`POST /api/push/status/ack`（查看即已读）、`POST /api/push/test`（真实路径直测，不过预算门不落 inbox，测试记账 read=true）；前端 pushdot.js 管设置齿轮红点（boot/WS/重连三处刷新），设置页通知区逐渠道「上次送达」状态行 + 「发送测试」按钮。语义存档：手机推送配置即发与桌面在线无关；同机去重（桌宠开→气泡/关→横幅/后台→系统通知）；webpush 零在线才兜底；未配置渠道不发不记账不亮灯。
  验收：pytest 全绿 + ruff 零告警 + i18n/CSP 守卫通过；手工链路：假 key → 提醒触发 → 齿轮红点亮 → 通知区显示失败原因与出路 → 修 key → 发送测试成功 → 状态 ok 红点灭。
```

- [ ] **Step 2: 全量门槛**

Run: `uv run pytest -q && uv run ruff check src tests main.py scripts tools`
Expected: 全绿零告警（当前基线 510 用例 + 本计划新增约 10 个）

- [ ] **Step 3: e2e 冒烟（可选但推荐）**

Run: `node tools/e2e_models.mjs`
Expected: 通过（隔离实例，不碰真实配置）

- [ ] **Step 4: 提交**

```bash
git add TASKS.md
git commit -m "docs(tasks): T61 任务卡 —— 通知渠道健康

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## 提交者本机实例的顺带处置（非本计划范围，用户手工）

- 仓库实例 `config.yaml` 的 `bark_url/bark_key` 是占位值：Task 7 上线前可先在设置页填真值；或直接开启 webpush（本机 pywebpush 已具备，`import pywebpush` 已验证）
- 装好的桌面应用连的是自己内置后端（`%APPDATA%\<应用标识>\`，sidecar.rs:104），与仓库实例不是同一本账——要共用记忆/待办，在桌面应用设置 → 连接里填 `127.0.0.1:8317` + 令牌
