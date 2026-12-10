# Echo 架构

## 总体分层

```
┌─ 接入层(薄客户端, 零业务逻辑) ─────────────────────────────┐
│  Web(原生 ES Modules, 零构建) │ Tauri v2 桌面壳 │ 手机浏览器  │
│  客户端只填「后端地址 + 令牌」                                 │
└──────────┬──────────────────────────┬────────────────────┘
           │ REST + SSE(对话流)        │ WebSocket(主动推送)
┌──────────▼──────────────────────────▼────────────────────┐
│ api/        HTTP 接口层: 路由/鉴权/文件/静态托管            │
├───────────────────────────────────────────────────────────┤
│ services/   业务编排: chat(对话用例) tasks(任务)            │
│             ingest(链接摄取) triggers(主动触发) push       │
├───────────────────────────────────────────────────────────┤
│ agent/      智能体编排模式:                                │
│             context(上下文组装) tools(工具注册)             │
│             loop(AgentLoop) compaction(滚动压缩)           │
├──────────────────────┬────────────────────────────────────┤
│ memory/              │ llm/                                │
│  engine.py 本地引擎   │  gateway.py 模型网关(唯一出口)        │
│  mem0_backend.py     │  - 流式/工具/视觉/embedding          │
│  (工厂切换后端)       │  - thinking 分级注入与降级            │
├──────────────────────┴────────────────────────────────────┤
│ db/         SQLAlchemy 2.0 async + SQLite(WAL) + FTS5      │
│             models / engine / migrations(user_version)    │
└───────────────────────────────────────────────────────────┘
```

依赖方向严格单向向下：`api → services → agent → memory/llm → db`。
agent/ 不 import services/（tools.py 例外：任务工具委托 TaskService，这是组合而非分层穿透）。

## 一次对话的数据流

```
POST /api/chat (SSE)
 └─ services/chat.ChatService.stream_chat
     1. 取历史(ContextBuilder.history) → 落用户消息
     2. 消息含 URL? → services/ingest 抓正文+摘要 → 存情景记忆
     3. ContextBuilder.build_system:
        人设 + 情绪协议 + 时间 + 会话滚动摘要
        + 长期画像(profiles 全量) + 相关记忆(检索 top-k) + 待办摘要
     4. AgentLoop.run(纯事件流, 不感知持久化):
        模型流式 → 工具调用? → ToolRegistry.execute → 回填 → 再调模型(≤4轮)
        产出: delta / tool / final 三类事件
     5. 情绪标签剥离 → assistant 消息落库(中断时部分文本兜底落库)
     6. 后台任务: 记忆抽取(memory.extract_from_conversation)
                 + 滚动压缩(compaction.maybe_compact)
```

## 记忆子系统

两套实现，`memory.backend` 配置切换（`create_memory_backend` 是唯一切换点）：

### local（内置引擎）
- **写入**: 两阶段 —— 小模型抽取候选(JSON) → 每条拿回相似旧记忆 top3 → LLM 裁决 ADD/UPDATE/DELETE/NONE
- **检索**: 三级 —— 向量(numpy 暴力余弦, 阈值 0.3) → FTS5(bigram 中文分词, 短查询 AND / 长查询 OR+rank) → LIKE(单字兜底)
- **打分**: 三因子 `0.6*相关度 + 0.25*时近性(7天半衰期) + 0.15*重要性`（斯坦福 Generative Agents）
- **反思**: 睡眠时整理 —— merge 重复 / stale 过时 / insight 归纳洞察（参考 Letta sleep-time compute）

### mem0（mem0 语义大脑 + 本地目录账本）
- **语义层**: mem0 `AsyncMemory` —— LLM 抽取合并 + Qdrant local 模式向量存储（`data/qdrant/`，无服务进程）
- **目录层**: 复用 `memories` 表（加 `mem0_id` 映射列）—— UI 列表 / 画像注入 / FTS 回退 / 重排元数据
- **一致性**: 双边同步写；mem0 删真删、目录只停用；mem0 故障时自动回退 local 检索与目录写入（可用性优先）
- **定制**: `EchoLLM` provider 解决 mem0 默认 max_tokens=2000 与 GLM thinking 的冲突；中文 custom_instructions 覆盖英文提示词

### 智能体自编辑（两后端共有）
`remember / recall / forget` 三个工具让模型像 MemGPT/Letta 一样主动管理自己的记忆。

## 上下文窗口管理

- 检索窗口：最近 `llm.max_history`(20) 条
- 滚动压缩：会话超过 `memory.summarize_after`(40) 条时，窗口外旧消息 + 旧摘要 → LLM 压缩成 ≤300 字摘要，注入 system prompt（Anthropic compaction 模式）

## 模型网关的思考型模型适配

GLM-5.3 等强制思考模型有两个坑，网关统一处理：
1. **思考参数的形态因厂商而异**（`src/echo/llm/thinking.py`）：GLM 认 `extra_body.thinking.type = low|high|max`；火山方舟只认 `thinking.type = enabled|disabled`，档位走 `reasoning_effort`（`low` 塞进 `type` 会 400 `invalid value low`）；DeepSeek/Ollama 两个都不认。网关按 `type → effort → 不发` 阶梯试错，只对"思考参数不认"的 400 降级（别的 400 原样抛出），成功后记住形态，换端点（`reload`）时重置。mem0 的内部调用共用同一套规则。
   设置页「测试连接」也带当前档位发一次 —— 否则会出现"测通了、一发消息就 400"。
2. **绝不设 max_tokens 上限** —— 思考 token 会占用配额导致正文为空

## 会话级模型选择（T57）

模型与思考档位挂在**会话**上（`sessions.provider/model/thinking`，空 = 继承全局默认），参考 ZCode 的 `modelSelection`：

- 对话区输入框上方的模型按钮列出所有**已配置好**的供应商与模型，加一条思考强度分段控件；切换只改当前会话，不动全局默认。
- 设置页「模型 → 通用设置」只管**新会话的默认值** + 内部调用档位（收在「高级」里）。点供应商详情里的模型仍然切全局默认。
- 网关按 `(base_url, api_key)` 缓存客户端 —— 会话跨供应商切换时不能串台；思考形态也**按端点**各记各的（GLM 学 `type`、方舟学 `effort`，互不污染）。
- 新会话的首条消息把选择一起落库（`POST /api/chat` 的 `provider/model/thinking`）；已有会话单独改走 `PATCH /sessions/{sid}`，且不顶 `updated_at`（换模型不是"最近活跃"）。

## 事件协议

SSE（对话）: `session / delta / tool / emotion / status / done / error`（契约测试钉死, 见 tests/test_local_mode_guard.py）
WS（推送）: `hello / trigger / task_due / change / config / agent_status / ping-pong 心跳`（trigger 与 task_due 均携带 `level` 与 `reason`——"为什么现在来找你"; `change` 带变更表的 kinds, 各视图就地刷新; `config` = 配置热更新; `agent_status` = 干活相位 thinking/tool/idle, 相位变化才发——桌宠「思考中/用工具」演出）

## 主动打扰预算（ADR-009）

一切主动消息分三级：**P0** 到期/逾期提醒（规则触发必达，需 level≥2）、**P1** 早报/晚报/自定义节律（每日一次，需 level≥3）、**P2** 软打扰（模型判断，每日限额+冷却，需 level≥4）。`proactivity.level`（0-5）页面可调；预算门只管"送达"（WS 广播/推送），消息永远写入「Echo 提醒」会话可审计。调度循环内嵌到期扫描（`scan_task_due`，每 30s），每条待办每天至多一次、改期后重新武装。

## 部署形态

单进程 `python main.py`。Docker 单镜像。存储全在 `data/`：
```
data/
  echo.db            元数据+FTS(SQLite WAL)
  files/             附件(内容寻址 sha256)
  qdrant/            mem0 向量库(local 模式)
  mem0_history.db    mem0 历史
  triggers_state.json 触发器状态(当日是否已发)
```
