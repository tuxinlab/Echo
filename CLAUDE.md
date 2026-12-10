# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目定位

Echo —— 私有化自托管的个人第二大脑（中文社区为主）：永久记忆、待办规划、日程、主动提醒、桌宠。单进程后端 `python main.py` 即全部（FastAPI + Uvicorn 异步，默认 `127.0.0.1:8317`），客户端（Web 零构建 / Tauri v2 桌面壳 / PWA）只填「后端地址 + 令牌」。数据全在 `data/`（已 gitignore），备份 = 拷目录。

## 常用命令（均已验证）

```bash
uv sync                                            # 安装依赖（含 dev；uv.lock 锁定全 wheel，不碰系统 Python）
uv run pytest -q                                   # 全量测试（现 446 个，真实 SQLite + 假网关，不触网）——提交前必须全绿
uv run pytest tests/test_memory.py -q              # 跑单个文件
uv run pytest tests/test_chat.py::test_name -q     # 跑单个用例
uv run ruff check src tests main.py scripts tools  # lint，必须零告警（已验证通过）
uv run python main.py                              # 启动（读 config.yaml；--port 8318 可换端口）
node tools/e2e_models.mjs                          # 无头 Chrome 端到端（隔离实例，不碰真实配置）
```

可选依赖组：`uv sync --extra pet`（素材管线 Pillow）、`uv sync --extra webpush`（浏览器推送兜底）。

桌面端（Tauri v2，Rust 壳 + 内置后端 sidecar）：

```bash
cd desktop && npm install
npm run dev        # tauri dev 热重载
npm run build      # 出 NSIS 安装包
cd src-tauri && cargo test && cargo clippy   # 壳的单元测试与静态检查
```

CI：GitHub Actions 在 Python 3.10/3.11/3.12 矩阵跑 ruff + pytest（[.github/workflows/ci.yml](.github/workflows/ci.yml)）；`desktop.yml` 在 `v*` tag 自动出安装包并发布 Release。

## 架构（分层单向）

依赖方向：`api → services → agent → memory/llm → db`。既有例外仅限 agent 层：`context.py`/`compaction.py` 直接读写 DB，`context.py`/`tools.py` 组合 `TaskService`/`EventService`；新代码不要扩大这些例外（`loop.py` 必须保持纯事件流）。新代码找不到归属层时，说明设计需要重新想（[docs/CONTRIBUTING.md](docs/CONTRIBUTING.md)）。

```
src/echo/
  api/         HTTP 接口层：routes/（chat/tasks/events/memories/pet/mcp…）+ app/ws/deps/changes/origin
  services/    业务编排：chat · tasks · events · ingest · triggers(主动性引擎) · planner · push · webpush
  agent/       智能体编排：context(上下文组装) · tools(工具注册) · loop(AgentLoop ~150行自研) · compaction · emotion
  memory/      local 内置引擎 ⇄ mem0 后端（双实现）
  llm/         gateway.py 模型网关——所有模型调用的唯一出口（流式/工具/视觉/embedding/thinking 适配）
  db/          SQLAlchemy 2.0 async 模型 + PRAGMA user_version 顺序迁移（现 v10，语句全部幂等）
  pet/         桌宠：design(参数猫 JSON schema) · prompts · sheet/avatar(素材管线，可选 Pillow)
web/           薄客户端：原生 ES Modules 零构建（ADR-007），param-pet.js 是参数猫 canvas 渲染器
desktop/src-tauri/src/   Rust 壳分模块：tray/sidecar/hit_test/privacy/fullscreen/autostart/updater/discover…
```

关键不变量：

- **AgentLoop 不感知持久化**：`agent/loop.py` 只产出纯事件流，不碰 DB；落库决策在 services/chat.py。`ContextBuilder`/`compaction` 是 agent 层既有例外（直接读写 DB），`tools.py` 委托 TaskService/EventService（组合，非分层穿透）——不要把持久化逻辑塞回 loop.py。
- **记忆后端唯一切换点**：`create_memory_backend()`（src/echo/memory/__init__.py）。新记忆能力先确认 local 和 mem0 两个后端都成立。
- **Web 客户端零构建**：`web/` 是原生 ES Modules，不引打包器/框架（ADR-007）；HTML 禁止内联 `<script>`（CSP `script-src 'self'` 会静默挡掉，tests/test_local_mode_guard.py 钉死）；新增界面文案走 `t()`，中英两份语言表 key 与占位符必须一致（tests/test_i18n.py）。
- **HTTP/SSE/WS/MCP 契约是公共接口**：SSE 七事件（session/delta/tool/emotion/status/done/error，契约测试钉死于 tests/test_local_mode_guard.py）；WS 推送（hello/trigger/task_due/change/config/agent_status + 心跳）；MCP 的 15 个 `echo_*` 工具名与参数（src/echo/api/routes/mcp.py）。改事件名/字段/工具名 = 破坏所有客户端，需先在 issue 讨论。
- **主动性预算门（ADR-009）**：一切主动消息分 P0（到期必达）/P1（早晚报，每日一次）/P2（模型判断软打扰，每日限额+冷却）三级过 `triggers.py` 预算门；预算门只管「送达」，消息永远落「Echo 提醒」会话可审计。新增主动性功能必须走这道门。
- **思考型模型两坑由网关统一处理**：thinking 参数各家形态不同（GLM `thinking.type=low` / 方舟 `reasoning_effort` / DeepSeek 不认），网关按阶梯降级并**按端点**记住成功形态（`src/echo/llm/thinking.py`）；绝不设 max_tokens 上限（思考 token 占配额会致正文为空）。测试连接必须带档位，否则测不出真实路径。
- **模型选择在会话上，不在全局**：`sessions.provider/model/thinking` 空 = 继承全局默认；对话区选择器切的是当前会话，设置页只管新会话默认值。网关按 `(base_url, api_key)` 缓存客户端（跨供应商会话切换不能串台）。
- **安全边界**：默认只听 127.0.0.1；对外监听必须配 `auth.tokens`（否则拒绝启动）；ingest 抓链接默认拒绝私网地址（SSRF 防线，tests/test_ingest_guard.py 有守卫测试）。

## 测试模式（新功能必须带测试）

tests/conftest.py 提供可复用的既有模式，不要另起炉灶：

- `make_test_cfg(tmp_path)` —— 隔离配置（数据落临时目录，不碰真实 config.yaml/data/）
- `FakeGateway` —— 脚本化 LLM 网关：`astream` 按 script 逐轮回放，`complete` 按 system 关键词分流（「记忆抽取器」「记忆合并器」「任务规划器」等）；漏写 `usage` 字段会让 /api/settings 在测试里 500（前车之鉴，见注释）
- `db` fixture —— 真实 SQLite（临时目录），不 mock 数据库
- 全套测试不触网不花钱；pytest `asyncio_mode = "auto"`，async 用例无需装饰器

## 约定

- 提交信息：conventional commits 前缀 + scope（`feat(desktop): T54 …`），描述用中文并引用 [TASKS.md](TASKS.md) 的 T 号（TASKS.md 是任务卡清单，每张卡带入口文件与验收标准）
- 一个 PR 一件事；重构与功能不混
- 代码标识符用英文，中文注释欢迎（项目文档与注释以中文为主）
- 改文档时 README.md（中）/ README.en.md（英）同步修改
- `config.yaml` 与 `data/` 是本地文件（gitignored），模板见 config.example.yaml；报告 issue 时不要原样贴 config.yaml（先抹 api_key）

## 关键文档

- [docs/architecture.md](docs/architecture.md) —— 分层与数据流（动手前必读）
- [docs/adr.md](docs/adr.md) —— 12 条决策记录（分层、Tauri、自研 AgentLoop、双时态记忆、打扰预算等）
- [docs/config.md](docs/config.md) / [docs/deploy.md](docs/deploy.md) —— 配置与部署
- [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md) —— 贡献流程
