# 决策记录（ADR）

> 按时间倒序。每条：背景 → 决策 → 理由 → 逃生通道。

## ADR-009 双轨记忆显式分离 + 主动打扰预算（2026-09，调研产出）

**背景**：第二轮个人 AI 生态调研（见 [research-2026-09.md](research-2026-09.md)）。社区共识指出此类产品两大死因：事务与联想混在一个向量库（检索失败=漏提醒=信任崩塌）；主动消息无全局节制（变通知骚扰器→用户关通知→产品死）。T4/T5/T27 等主动性功能动工在即，先立地基。

**决策**：
1. **双轨显式分离**（既有事实升格为约束）：事务轨（Task/触发器状态）只走 SQLite + 确定性扫描——到期提醒**绝不**依赖向量召回或 LLM 记忆；联想轨（Memory）允许模糊、允许漏。两轨在上下文组装时同时注入。
2. **打扰预算**：一切主动消息分三级——P0 硬提醒（规则触发：到期/逾期，必达，无上限）、P1 节律（早报/晚报，固定时刻，每日各一次）、P2 软打扰（久违话题/意图复活，模型判断，**每日 ≤1 次 + 冷却期 + 用户可调主动性等级 0-5**）。预算记账扩展 `triggers_state.json`，所有主动消息必须携带 meta 说明"为什么现在来找你"（触发原因/关联对象）。

**理由**：信任是一次性的。事务轨确定性是"太监靠得住"的产品根基；P2 预算是"察言观色而非勤快"的工程化——材料原话：太监的精髓不是勤快。

**逃生通道**：主动性等级 0（完全不主动）一行配置可回到纯被动；双轨分离不改表结构，只是写入路径约束。

## ADR-008 记忆层：mem0 直接集成 + 本地目录账本（2026-09，1.0）

**背景**：全网调研个人记忆系统（mem0/Letta/Graphiti/Memobase/cognee/MemOS/A-MEM/LangMem/MemU 等）。
**决策**：双后端工厂 —— `local` 内置引擎（默认）+ `mem0` 后端（`AsyncMemory` + Qdrant local + `mem0_id` 目录映射）。
**理由**：mem0 是唯一同时满足"纯 pip 库 / 官方支持 Ollama 与自定义 base_url / Qdrant 内嵌免服务进程 / Apache-2.0"的项目；但提示词英文硬编码、带 PostHog 遥测 → 用 `EchoLLM` provider 整体替换其 LLM（修 max_tokens/thinking 冲突）+ 中文 custom_instructions + `MEM0_TELEMETRY=FALSE`。其余项目（Graphiti/MemOS 需 Neo4j、Memobase 需 PG+Redis、Letta 是完整 server）卡在外部服务，仅作设计参考。
**逃生通道**：`memory.backend: local` 一行切回；目录账本始终是完整真相源。

## ADR-007 前端：无构建 ES Modules（2026-09，1.0）

**背景**：719 行单文件 app.js 拆分时，选 vanilla 模块化 vs Vite+框架。
**决策**：原生 ES Modules（`web/js/`），零构建零 Node 依赖。
**理由**：设计铁律"客户端零业务逻辑的薄壳"——薄到不需要框架；克隆即用是自托管项目的加分项；Tauri 壳与浏览器共用同一份静态文件。
**逃生通道**：HTML/HTTP 契约不变，未来要上框架随时整体替换 web/。

## ADR-006 Agent 编排：自研 ~150 行 AgentLoop，不引框架（2026-09，1.0）

**背景**：评估 LangGraph/PydanticAI/OpenAI Agents SDK/CrewAI/AG2/smolagents/instructor。
**决策**：自研。`AgentLoop`（loop.py）只做"调模型→执行工具→回填→再调"，产出语义化事件流；工具注册参考 PydanticAI 依赖注入（ToolRegistry 持有 memory/TaskService）；命名参考 OpenAI Agents SDK 的 Runner/max_turns。
**理由**：单用户 6 工具场景下图/角色/群聊编排全是负资产；框架的事件模型会与私有 SSE 协议（session/delta/tool/emotion/done）打架，适配层代码量超过自研本身；小而清晰的 loop 本身是开源卖点（smolagents 1000 行核心 29k star 的先例）。
**逃生通道**：AgentLoop 是独立类，换实现不动 services。

## ADR-005 工具链：uv + Python ≥3.10 + src layout（2026-09，1.0）

**背景**：原 venv 是 Python 3.9（已 EOL，主流记忆/agent 库要求 ≥3.10）。
**决策**：uv 管理工具链（独立 Python 3.12，不碰 conda）、pyproject.toml + uv.lock（全 wheel）、src layout、ruff + pytest、GitHub Actions 3.10–3.12 矩阵、Dockerfile 用官方 uv 镜像。
**理由**：2026 年新开源项目主流形态；uv.lock 根治 Windows 编译器缺失问题；src layout 防测试误 import。
**逃生通道**：`.python-version` 钉 3.12，CI 矩阵保证 3.10 兼容。

## ADR-004 向量检索：numpy 暴力 + sqlite-vec 预留（2026-09 调研确认）

**决策**：个人规模（≤10 万条 × 1024 维 ≈ 400MB）numpy 暴力余弦几十毫秒，零依赖。
**理由**：LanceDB 引入百 MB 原生栈；chromadb 全家桶；faiss Windows 无 wheel。mem0 后端的向量需求由 Qdrant local 模式承接。
**逃生通道**：`VectorStore` 接口位预留，sqlite-vec（MIT, py3-none-win_amd64 wheel）作可选 extra。

## ADR-003 主动推送：WebSocket 直达（V0.x）

**决策**：`/ws` 长连 + 客户端原生通知（Tauri notification / Web Notification）；ntfy/Bark 降级为可选转发。
**理由**：推送对象就是用户正在用的载体，不装第三方 App。
**逃生通道**：Web Push（VAPID）作离线兜底（TASKS T21）。

## ADR-002 桌面壳：Tauri v2（V0.x）

**决策**：Rust + 系统 WebView2，正式路线。
**理由**：比 Electron 省内存/体积一个量级；托盘/原生通知/单实例插件齐全。
**逃生通道**：壳薄可换（Electron 备选）。

## ADR-001 元数据：SQLite + WAL（V0.1）

**决策**：SQLite(WAL) + FTS5(bigram) + 目录文件；SQLAlchemy 2.0 async。
**理由**：30 年百万行量级远低于上限；目录即备份；FTS5 是 SQLite 内置能力。
**逃生通道**：SQLAlchemy 可移植 SQL，可换 PG。

## 已废弃 / 修订

- **V0.x 的"自研记忆为唯一方案"** → ADR-008 修订为双后端（用户 1.0 决策：mem0 直接集成）。
- **requirements.txt / pytest.ini** → 并入 pyproject.toml（ADR-005）。
