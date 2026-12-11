# 设计：通知渠道健康（送达可见 + 发送测试 + 设置红点）

- 日期：2026-12-11
- 状态：已确认（用户批准 8 节设计）
- 起因：真实案例——用户待办「发布新的代码」到期（11:13），提醒正常落库「Echo 提醒」会话，但三条实时送达通道全部哑火：bark 手机推送填的是占位值（`bark_url: https://api.day.app/x` / `bark_key: secret-bark`）每次 4xx、只留一行 console 日志用户无感知；webpush 未配置；WS 广播时刻无在线客户端。结论：送达链路缺「失败可见 + 可验证」一环。

## 1. 目标与不做的事

**目标**：配置好的送达通道默认都发（现状已满足，本次存档语义）；渠道故障**可见、可当场验证、有出路**。

**不做**（YAGNI，均有明确理由）：
- 离线补发队列/消息补推——提醒永远以「Echo 提醒」会话落库为准（ADR-009：预算门只管送达，记录不丢）
- 新增 WS 事件类型——`change.kinds` 已够用，公共契约不动
- 多台手机同推——`push.provider` 单选（bark/ntfy 任选其一）维持
- webpush 依赖转正 core——桌面安装包（PyInstaller）已随 dev 组打进 pywebpush；源码用户 `uv sync --extra webpush` 一条命令；未安装时设置页已有明确提示文案（webpush.py `generate_vapid_keys` 的 RuntimeError）

## 2. 数据：送达账本

`data/triggers_state.json` 新增 `delivery` 段（复用既有原子写与 `_load_state` 损坏兜底；旧账本无此键天然兼容）：

```json
"delivery": {
  "push":    {"result": "fail", "at": "2026-12-11 11:13:22",
              "hint": "推送失败(bark): … —— 4xx 多为 bark_url/bark_key 不对…", "read": false},
  "webpush": {"result": "ok", "at": "…", "hint": "", "read": true}
}
```

- **记账方是 `triggers._deliver`**（调用方记账）；`push.py`/`webpush.py` 保持纯投递
  - `send_push` 返回值改为 `(ok: bool, hint: str)`——现 hint 文案（4xx 出路提示）从 log 里提出来复用；调用方仅 `_deliver` 与新测试端点，非公共契约
  - `send_web_push` 返回值改为 `(sent: int, total: int)`——区分「没订阅过」与「订阅了但全失败」；调用方同上
- **红点亮条件**：任一渠道 `result == "fail" && read == false`
- **灭灯**：打开设置页通知区触发 ack；或下次后台投递成功覆盖 `result: "ok"`（故障自愈自动灭灯）
- webpush 特例：`total == 0` → `result: "none"`（未订阅任何浏览器，不算故障、不亮灯）
- 后台投递失败记 `read: false`；成功覆盖后 fail 不复存在；测试端点的投递记账一律 `read: true`（用户在场，已亲眼看到结果）

## 3. 后端

路由全部挂在 `src/echo/api/routes/webpush.py` 同文件，位于 `/api` 鉴权树内（`require_auth` 自动生效）：

| 端点 | 行为 |
|---|---|
| `GET /api/push/status` | 返回 `{"push": {…}, "webpush": {…}, "unread": bool}`；`unread` = 任一渠道 fail 且未读 |
| `POST /api/push/status/ack` | 全部渠道置 `read: true` |
| `POST /api/push/test` | body `{"channel": "push" \| "webpush"}`；真实投递一条「Echo 测试提醒」，**不过预算门、不落 inbox**（用户主动动作，直接打真实路径）；返回 `{ok, hint, sent, total}` |

广播：`_deliver` 后台投递失败时 `hub.broadcast({"type": "change", "kinds": ["push_status"]})`。

**兼容性**：三个端点纯增量；`change.kinds` 新增值——已核实 `web/js/live.js` 的 `refreshChanged` 对未知 kind 无分支即忽略，旧客户端安全。

## 4. 前端（零构建约定，ADR-007）

- 设置页「通知与推送」区（`web/js/ui/settings.js` notifySection）：
  - 每渠道新增一行「上次送达」状态：✓ 成功（+时间）/ ✗ 失败（+时间+原因）/ 未配置 / 未订阅
  - 每渠道新增「发送测试」按钮，点击当场投递，结果即时 toast
- 设置入口红点（`#btn-settings`，main.js）：boot 拉一次 status；WS `change.kinds` 含 `push_status` 时再拉（live.js `refreshChanged` 加一个分支）；`reconcile`（WS 重连/回前台）清单带上 `push_status`，断线期间发生的失败不漏；打开通知区时 ack + 灭点
- 红点样式复用「提醒」页未读点的既有模式
- i18n：`zh-CN.js` / `en-US.js` 两份语言表 key 与占位符同步（`tests/test_i18n.py` 钉死）；无内联 `<script>`（CSP `script-src 'self'`，`tests/test_local_mode_guard.py` 钉死）

## 5. 送达语义存档（均为现状，写死免得将来含糊）

1. 手机推送：配置即发（provider ≠ none 且字段齐），与桌面客户端在不在线无关
2. 同机去重（T52 现状）：桌宠开 → 宠物头顶气泡；桌宠关 → 主窗应用内横幅；窗口在后台 → 系统通知
3. webpush（T21 现状）：所有 WS 客户端零在线时才兜底，避免双重打扰
4. 未配置渠道：不发、不记账、不亮灯

## 6. 测试（TDD，conftest 既有模式）

pytest 用例（真 SQLite + 假网关，mock httpx/pywebpush，不触网）：
1. `send_push` 成功 / 4xx / 网络异常 → 账本 `ok`/`fail` + hint 正确
2. 后台投递 fail → `unread: true`；成功覆盖 → `unread: false`
3. ack 后 `read: true`
4. webpush `total==0` → `none`；部分失败 → `fail`；全成功 → `ok`
5. 后台失败时广播 `change.kinds` 含 `push_status`
6. `/push/test` push / webpush 两分支返回与记账（`read: true`）
7. 新端点无 token 返回 401（复用 local_mode_guard 风格）

前端由现有测试钉住的部分：i18n 两表一致、CSP 无内联脚本；另配手工验收清单：
配假 key → 触发提醒 → 齿轮红点亮 → 设置页看到失败原因与出路 → 修正 → 「发送测试」成功 → 状态 ok、红点灭。

## 7. 影响分析

- **不碰**：AgentLoop、记忆、SSE 七事件、WS 既有事件类型、MCP 工具契约、config.yaml 结构、旧账本兼容
- **触碰**：`push.py` 返回值、`webpush.py` 返回值、`triggers._deliver`、`routes/webpush.py`、`settings.js` 通知区、`live.js`、`main.js`（红点）、`locales/zh-CN.js`、`locales/en-US.js`、`TASKS.md`（任务卡）

## 8. 提交者本机实例的顺带处置（非代码）

- 假 bark key 在设置页填真值即可修好手机推送；或先开启 webpush（生成密钥 → 浏览器订阅，本机依赖已具备）
- 提醒：`config.yaml` 内含真实 LLM api_key 与 auth token，本地文件已 gitignore，勿外传/截图
