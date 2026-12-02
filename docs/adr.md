# 决策记录（ADR）

> 按时间倒序。每条：背景 → 决策 → 理由 → 逃生通道。

## ADR-012 壳的平台感知：检测即广播，决策留前端/后端（2026-11，T49/T50）

**背景**：借鉴 KuroCat 引入密码防偷窥/全屏勿扰/开机自启/自动更新(T22/T49/T50)。原铁律是"壳零业务逻辑"(main.rs 自述)，而密码检测、全屏判定天然是平台事实，只能由壳感知；壳一旦开始"决定要不要打扰用户"，薄壳就名存实亡。

**决策**：
1. **壳只做「平台事实检测 → 事件广播」**：`privacy.rs`(输密码) / `fullscreen.rs`(全屏忙) 边沿广播 `pet-privacy` / `pet-fullscreen` 到 pet+main 双窗；静音与否、怎么表现（🙈 徽标、冻结跟随、横幅静音）全部由页面决定。推送照旧走后端预算门(ADR-009)，P0"必达"语义不变——静音只在呈现层，消息照常落「Echo 提醒」会话。
2. **AI 干活状态用推模型**：chat 路由在 SSE 相位变化时广播 `agent_status`（参考 KuroCat 的 agent 伴侣——状态由业务方主动推，而非各端轮询），后端一次广播、所有端消费。
3. **更新器自写不引签名体系**：GitHub Releases 清单 + 下载流式 SHA-256 比对 `assets[].digest` + NSIS `/S` 静默安装（KuroCat 同款取舍）；`UPDATE_REPO` 留空即禁用。

**理由**：检测能力是平台事实不是业务；把它收在壳里、把决策留在原有位置，ADR-007（薄客户端）与 ADR-009（预算门）的边界都不动。KuroCat 证明了这条路能走很深（UIA 兜底 + 熔断器这类工程细节放壳层最合适——它们是"如何可靠感知"而不是"要不要打扰"）。

**逃生通道**：事件无人监听时落地即弃零开销；autostart/update 都可一行禁用（不注册/UPDATE_REPO 留空）；`emit_all` 只发不收，未来加平台事实照此模式扩模块即可。

## ADR-011 可信度贯穿召回（2026-09，V0.8/T33）

**背景**：T30 给记忆加了 `confidence/status`，但只用于面板展示——LLM 召回注入时仍把"我猜的"与"你确认过的"同等直陈，模型会把低置信记忆当既定事实说出口。

**决策**：
1. **打分乘数**：`scoring.trust(m)` 乘进综合分（向量与 FTS 两路）——confirmed 1.1、corrected 1.0、unsure/shelved 0.55、unconfirmed 0.9+0.1×confidence 且超 30 天未确认再 ×0.85。存疑不消失，只是下沉，可复核可复活。
2. **注入标记**：只有 confirmed/corrected（或确认过）的记忆直陈，其余注入时前缀"（未确认）"；同主题近似重复（difflib ≥0.55）只注入得分最高的一条。
3. **措辞分级**：存在未确认条目时，系统提示词注入"我记得你之前提过…如果不对请纠正我"句式约定 + 用户当轮纠正立即修正；recall 工具结果带 status 字段。
4. **情绪性否定两次规则**：MERGE 新增 `downgrade` 裁决——用户情绪性/一时否定（"没兴趣了"）只降权不取代；同一条再次被 downgrade（已 unsure）自动升级为 supersede。EXTRACT 不抽一时情绪与玩笑。

**理由**：材料"永远不让 LLM 相信它知道的一切"。信任分级让"纠正"有缓冲——一次抱怨不该抹掉长期偏好，反复否定才是真信号；UI 的确认/存疑操作由此获得检索层的真实反馈闭环。

**逃生通道**：trust 全是乘数因子，置 1 即回到旧行为；相似度阈值 0.55 可配；downgrade 误升级不影响数据（旧记忆仍留档可恢复）。

## ADR-010 双时态记忆：取代而非删除（2026-09，V0.8/T30）

**背景**：记忆合并器的 UPDATE/DELETE 会覆盖或停用旧记忆，"我以前喜欢晚上工作，现在不喜欢"这类偏好变迁无处可查；时间（created_at / occurred_at / valid_from / valid_until）需要成为一等公民。参考 Agent Memory 架构共识（Hindsight 的时间感知检索、GBrain 的可审计记忆）。

**决策**：
1. `memories` 增列：`occurred_at`（事件时间，与记录时间分离）、`valid_from` / `valid_until`（生效区间）、`confidence`、`status`（unconfirmed|confirmed|corrected|rejected|unsure|shelved 审计状态机）、`created_by`（extract|user|agent|reflect）、`supersedes_id`（指向被本条取代的旧记忆，构成历史链）、`last_confirmed_at`、`last_recalled_at` / `recall_count`（召回追踪）。
2. **有效性定义**："现行有效" = `active AND valid_until IS NULL`。`active` 只承担用户显式忘记（rejected，行永不物理删）；时间失效走 `valid_until`，两者正交。
3. **取代语义**：合并器新增 `supersede` 裁决（矛盾/过时时）——旧行关 `valid_until` + status=corrected 留档、新行带 `valid_from` + `supersedes_id` 开启；不再用 DELETE 表达"不再如此"。所有常规召回（向量缓存/FTS/LIKE/画像/recent/stale/top_intentions/today）只取现行有效。
4. **历史问答**：`recall` 工具加 `include_history`，放开有效期并附取代链与生效时间段；记忆面板升级审计页：语义置信标签（不暴露数字）+ ✓确认 / ✎修改 / ?存疑（降权保留）/ ↩跳回来源对话 / ✕忘记 + "含历史"开关；`GET /memories/{id}/source` 由 `source_message_id` 反查来源会话。
5. **新增 `trends` 工具**：按窗口聚合 fact/intention 的提及与活跃，支撑"我最近都在想什么"。

**理由**：AI 犯错可以纠正的前提是旧值还在；"我以前是不是…"是第二大脑区别于 ChatGPT 的体验。`active`/`valid_until` 正交让"用户删除"与"时间失效"互不污染；status/created_by 让"我猜的"与"你确认过的"在 UI 上语义可辨（T33 再把置信度贯穿进召回与措辞）。

**逃生通道**：历史查询只是 `include_expired` 参数，成本可控；mem0 后端的语义层仍走其自身合并，目录层双时态字段为可选增强（影子行缺字段时按默认值回退）。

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
