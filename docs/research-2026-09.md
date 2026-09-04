# 调研判断报告 · 2026-09：个人第二大脑 / Personal State OS 生态

> 背景：收集了三份外部调研材料（开源项目盘点 ×2、架构选型建议 ×1），主题是"个人第二大脑 / AI 伙伴 / Personal State OS"。
> 本报告是消化结论，不复述材料——每一条只回答三个问题：**Echo 是否已实现？是否有增量价值？落点在哪？**
> 结论先行：约六成建议 Echo 已实现或已有 ADR 决策；真正的增量集中在四个盲区——
> **打扰预算、意图追踪、记忆时间有效期、Today 整合页**；另有若干建议与既有 ADR 冲突，明确不采纳。

## 一、材料核心论点 vs Echo 现状

### 1.1 已实现（材料在"建议"Echo 已经做到的事）

| 材料主张 | Echo 现状 | 位置 |
|---|---|---|
| 记忆双轨：事务走确定性 DB+调度，联想走向量 | Task 表（due_at 扫描）与 Memory（向量+FTS）已分轨 | `db/models.py`、`services/triggers.py` |
| 记忆可溯源（关联原始消息） | `Memory.source_message_id` 已有 | `db/models.py:49` |
| 巩固管道（夜间去重/合并/过时清理/洞察） | `reflect()`：merge / stale→停用 / insight | `memory/engine.py:250` |
| 原始数据不可变（Raw 与 Derived 分离） | 附件 sha256 内容寻址永存，记忆为派生物 | `db/models.py:73` |
| 推送通道：Bark(iOS) / ntfy(Android) + WebSocket | 三者全有 | `services/push.py` |
| 端是薄壳：服务端常驻，Web/Tauri/手机共用一套 API | 与材料描述的"理想架构"逐字吻合 | `docs/architecture.md` |
| 模型无关网关（云端⇄本地 Ollama 可切换） | `llm/gateway.py` 唯一出口 | ADR 体系 |
| "AI 不是老板，是内廷总管；不替用户执行操作" | README 第一段 + "不做 RPA" 边界 | `README.md:5` |
| 记忆检索打分：相关度+时近性+重要性 | 三因子打分（斯坦福 Generative Agents） | `memory/scoring.py` |
| 用户可管理记忆（删除） | 记忆面板列表/搜索/删除 | `web/js/ui/memories.js` |
| Tauri 而非 Electron；MVP 不上重框架（LangGraph 等） | ADR-002 / ADR-006 已决策 | `docs/adr.md` |
| Mem0 作记忆引擎候选组件（不绑死） | ADR-008 已集成双后端，local 为完整真相源 | `docs/adr.md` |

**判断**：材料对"这类产品该长什么样"的描述，很大程度上是对 Echo 现有架构的独立验证——方向没有走偏，不需要推倒任何东西。

### 1.2 增量采纳（四个盲区，按价值排序）

#### ① 主动打扰预算（材料洞察最强、且迫在眉睫）

材料论点：太监的精髓是察言观色，不是勤快。主动消息分三级——
- **P0 硬提醒**（规则触发：到期/逾期，必达）
- **P1 时机性**（固定节律：早报/晚报）
- **P2 唠嗑**（模型判断：久违话题、意图复活——**每日设上限 + 冷却期 + 从用户已读/回复行为学习容忍度**）

并要求每次主动打扰能回答"我为什么现在来找你"（触发原因/关联记忆/时机判断），UI 可查。

**Echo 缺口**：当前触发器只有 P1（固定 daily）+ 反思（不打扰用户）。但 TASKS 里 T4（到期推送）和 T5（久违话题召回）正要上——如果直接实现，恰好踩中材料警告的"通知骚扰器"死法：各触发器各自为政、无全局频率上限、无冷却。
**落点**：**必须在 T4/T5 之前先立地基** → ADR-009 已固化原则；实现卡见 TASKS T28。

#### ② 意图（Intention）作为一等公民 + 复活机制

材料论点：这类产品最独特的记忆不是"事实"而是"**我曾想做但后来忘了**"（学 Rust / 研究某项目 / 装修风格）。应单独建模 Intention，追踪"被提起次数"，当同一意图反复出现（4 次关注 AI 视频生成）时主动复活："这件事您今年已经提了 4 次，还做吗？还是其实不重要了？"——以及反向：连续延期 4 次的任务，该问的不是"今天做吗"而是"是不是其实可以放弃了"。

**Echo 缺口**：记忆 kind 只有 fact/profile/episode；任务状态只有 open|done|dropped，没有"想过但没排期"的栖息地（意图被塞进 episode 检索靠运气，或被建成 open 任务造成待办列表污染）。
**落点**：TASKS T27（intention 类型 + mention 计数 + 复活风格触发器 + snooze_count 深度联动）。

#### ③ 记忆时间有效期（时间作为一等公民）

材料论点："我以前喜欢晚上工作，现在不喜欢了"不该是 DELETE 旧记忆，而是旧记忆 `valid_until=今天` + 新记忆 `valid_from=今天`。将来问"我什么时候改掉晚上工作的"仍可回答。配合 confidence / last_confirmed 字段防 LLM 幻觉固化为"永久事实"。

**Echo 缺口**：`Memory.active` 是硬布尔（停用即翻篇），无 valid_from/valid_until、无置信度、无"用户确认"概念。
**落点**：TASKS T30（迁移 v3 + 抽取管线改写 + 记忆面板编辑/确认按钮）。实现成本最高，排在打扰预算和意图之后。

#### ④ Today 整合页（UI 蓝图）

材料给出了一个非常完整的"今日面板"版式，比现有分散的右栏 Tab（T1 日周视图 + T2 计划生成 + T7 投递箱）更有产品辨识度：

```
🔥 今天          ← T1/T2 的产出
□ 做第二大脑架构设计
□ Flink 问题处理
💭 你最近一直在想   ← 依赖 T27 的 mention 计数
• Second Me • Rust • Agent Memory
📥 还有 7 个未处理收藏 ← T7 投递箱
🕰 很久以前你想做     ← 依赖 T27 的意图复活
🤖 我想提醒你        ← 延期 4 次的那件事
```

**落点**：TASKS T29（把 T1/T2/T5/T7 的产出聚合为一个视图，等于给这些卡一个共同的验收出口）。

#### 次要增量（有价值但小）

- **兴趣升温检测**：材料"过去 30 天你的主要关注"条形图 / "三个兴趣正在持续升温"。依赖 mention 计数（T27 顺带做）。
- **"我是不是一直想做这个？"意图时间线**：列出某意图从首次提及→再次讨论→保存素材→正式决定的全时间线（T27 远期验收）。
- **iOS 快捷指令入口**：材料点破"手机随手收集要寄生在已有习惯里"——iOS 分享菜单弱于 Android，快捷指令（截图→POST /api/attachments）是接近原生的补位方案，成本一个下午。TASKS T32。
- **记忆审计增强**：现有删除按钮扩展为 ✓确认 ✎修改 ×删除（"确认"更新 last_confirmed，为 ③ 的 confidence 铺路）。并入 T30。

### 1.3 明确不采纳（与既有 ADR 冲突，材料未考虑到 Echo 的约束）

| 材料建议 | 不采纳理由 |
|---|---|
| PostgreSQL + pgvector 作核心库 | ADR-001/004 已定 SQLite(WAL)+numpy：单用户量级、目录即备份、零运维是 Echo 的产品承诺（"备份=拷 data/"）。PG 化违背"私有轻部署"定位。 |
| LangGraph 作编排层 | ADR-006 已评估拒绝：单用户 6 工具场景下框架是负资产，自研 AgentLoop ~150 行是卖点。 |
| Letta / Zep / Graphiti / MemOS 作记忆底座 | ADR-008 已评估：全部卡在外部服务（PG/Redis/Neo4j/server 进程）。仅作设计参考。 |
| 24h 屏幕录制（Screenpipe 方向） | 材料自己也强烈建议第一版别做（隐私/磁盘/OCR/推理成本全爆炸）。Echo 的碎片投递（用户主动截图）已覆盖 80% 价值。另注：Screenpipe 已核实为 source-available 商业许可（个人非商用免费），并非传统开源，二次集成需授权。 |
| 多 Agent 框架 / 个人助理 OS 当底座（QwenPaw / Leon / Hermes Agent / OpenClaw / Odysseus） | 2026-09-04 联网核验：这些项目**全部真实且多为重点项目**（QwenPaw 34.9k★ / Hermes Agent 数月内 ~90k→188k★ / OpenClaw 顶级热度 / Odysseus 86.8k★）。不采纳与存在性无关，而是定位：它们是"替用户执行"的 Agent OS/框架，与"不替用户干活"的产品边界冲突，且底座绑定会杀死 Echo 的自研薄核心。降级为**对标观察对象**（见二）。 |
| n8n 自动化 | 与"不做 RPA/自动化执行器"的产品边界冲突。且 n8n 已核实为 fair-code（Sustainable Use License），非 OSI 开源。远期若做"插件化提醒通道"再议。 |

### 1.4 联网核验结果（2026-09-04 实测，非转述材料）

**方法**：高置信名单逐仓抓取 GitHub 页面核对 star/协议/活跃/归档状态；存疑名单用搜索引擎交叉查证（GitHub API 本机匿名额度受限，改走页面抓取）。**结论：材料约七成项目真实，三成查无实据或描述失实——AI 生成调研必须逐条核验后再进决策。**

#### A. 验证属实（star 为 2026-09-04 页面读数）

| 项目 | 仓库 | Star | 协议 | 备注 |
|---|---|---|---|---|
| mem0 | mem0ai/mem0 | 64.7k | Apache-2.0 | 活跃；ADR-008 已集成，判断维持 |
| Letta | letta-ai/letta | 24.6k | Apache-2.0 | ⚠️ **主仓库已转落地页，V1 server 归档不再维护**（源码迁 letta-ai/letta-code）；设计参考价值不变，不可再当可部署底座 |
| Graphiti | getzep/graphiti | 30.6k | Apache-2.0 | 活跃；远期时序图谱参考 |
| Khoj | khoj-ai/khoj | 37.1k | **AGPL-3.0** | 活跃；最接近的成熟对标 |
| Second-Me | mindverse/Second-Me | 15.7k | Apache-2.0 | 活跃度疑似放缓（路线图停留在 2025-05） |
| Screenpipe | **mediar-ai**/screenpipe | 21.4k | **source-available 商业许可** | ⚠️ 非传统开源；个人非商用免费，商用需授权 |
| Trilium | TriliumNext/Trilium（原 zadam/trilium） | 37.7k | AGPL-3.0 | 原作者已移交社区维护 |
| Open WebUI | open-webui/open-webui | ~151k | 自定义（品牌保留条款） | 活跃；方向趋势验证 |
| LangGraph | langchain-ai/langgraph | 41k | MIT | 活跃；ADR-006 不采纳维持 |
| Hindsight | vectorize-io/hindsight | 22.3k | MIT | 活跃；**材料此条属实**，T30 前精读 |
| Karakeep | karakeep-app/karakeep | 28.8k | **AGPL-3.0** | 活跃；T7 交互参考（借交互无碍，勿拷代码） |
| Memos | usememos/memos | 62.8k | MIT | 活跃 |
| GPT-SoVITS | RVC-Boss/GPT-SoVITS | 61.5k | MIT | 活跃 |
| CosyVoice | **QwenAudio**/CosyVoice（原 FunAudioLLM） | 23.4k | Apache-2.0 | org 已改名 |
| FunASR | modelscope/FunASR | 20.2k | MIT | 活跃 |
| PaddleOCR | PaddlePaddle/PaddleOCR | 88.8k | Apache-2.0 | 活跃（2026-07 仍有更新） |
| trafilatura | adbar/trafilatura | 6.8k | Apache-2.0 | 活跃 |
| Vikunja | **go-vikunja**/vikunja | 5.3k | AGPL-3.0 | org 是 go-vikunja |
| Leon | leon-ai/leon | 17.5k | MIT | 2.0 开发者预览中 |
| vscode-pets | tonybaloney/vscode-pets | 4.2k | MIT | Echo T25 已打包，验证无误 |
| Open-LLM-VTuber | Open-LLM-VTuber/Open-LLM-VTuber | 13.6k | MIT | 活跃；T16 参考无误 |
| pixi-live2d-display | guansss/pixi-live2d-display | 1.5k | MIT | PixiJS v6 |
| three-vrm | pixiv/three-vrm | 2.1k | MIT | 活跃 |
| GBrain | garrytan/gbrain | 29.5k | MIT | **材料属实**：2026-04 发布，Markdown-in-Git→知识图谱，Garry Tan 自用生产脑 |
| QwenPaw | **agentscope-ai**/QwenPaw | 34.9k | Apache-2.0 | **材料属实**：阿里 AgentScope 团队（前身 CoPaw），v2.2.0 于 2026-09-03 发布；10+ IM 渠道/Tauri 桌面/ReMe 三层记忆 |
| Hermes Agent | NousResearch/hermes-agent | （~90k→188k★，第三方报道） | — | **材料"90k星"属实**； Nous Research 自进化 agent，Skills Hub 生态爆发 |
| OpenClaw | openclaw/openclaw | 顶级热度 | — | SOUL.md/IDENTITY.md 工作区人格文件即出自此项目；材料把 SOUL.md 归给"Hermes Agent"系张冠李戴 |
| Odysseus | odysseus-dev/odysseus | 86.8k | AGPL-3.0 | **材料属实**：PewDiePie 的自托管 AI 工作台，发布 24h 内 24k★ |
| FreeTodo | FreeU-group/FreeTodo | ~2k | — | AI 任务拆解，材料属实 |
| Atom Agent | rush86999/atom | ~1k | — | "time/tasks/notes/research 个人助理"，材料属实 |
| MoliTodo | gusibi/MoliTodo | — | MIT | 悬浮球桌面待办属实；**"内置 MCP 接口"未在仓库证实**，存疑 |
| Shrimp | cjo4m06/mcp-shrimp-task-manager | — | — | 项目真实，但它是 **Cursor 编程任务 MCP**；材料"通过 Todoist 任务工作、心跳触发"描述失实 |
| iai-personal-memory-engine | CodeAbra/iai-personal-memory-engine | 840 | MIT | 存在但个人项目规模，"比 Agent 搜索便宜 88%"之类的宣传无从考证 |
| NyaDeskPet | gameswu/NyaDeskPet | **15** | MIT | 存在但极早期个人项目，材料"非常适合参考整体架构"言过其实 |
| ClawBody | YUJIE2002/ClawBody | — | — | VRM 桌面透明覆盖层，属实 |
| OC-Pet | Yuexiye/oc-desktop-pet | — | — | PySide6 桌宠 + Hanako Agent 插件，属实 |

#### B. 查无实据（按材料描述无法定位，引用前必须再搜证）

| 材料所述 | 核验结果 |
|---|---|
| Anvaya（知识图谱第二大脑） | ❌ 无对应仓库；仅 LinkedIn 帖子提及，同名仓库均为无关项目 |
| SecondBrain（openintelligence-labs） | ❌ org 存在但无此仓库（org 下只有 homebrew-tap 等 3 个无关项目） |
| OpenTask（自托管单容器 REST 任务） | ❌ 未找到匹配项目 |
| MeaPet（PyQt5+Live2D+好感度） | ❌ 未找到；同类型真实项目是 DyberPet（ChaozhongLiu/DyberPet，PySide6，带 LLM 助手） |
| Live2DPet-Enhanced（精灵动画+情绪系统） | ❌ 该名未找到；最接近的是 x380kkm/Live2DPet（Electron，截屏感知+关键帧视觉记忆） |
| ai-todo（AI 可读 JSON CLI） | ❌ 该名未找到 |

#### C. 项目真实但材料描述失实（张冠李戴）

- **AgentPet**：真实项目是 **ntd4996/agentpet——Swift 写的菜单栏像素宠物，用于监视 Claude Code/Codex 等编码 agent 的运行状态**。材料所述"Electron+React+Pixi.js Live2D、四层记忆、微信/飞书集成"在原仓库无对应，属拼凑或幻觉。
- **Shrimp**：见上表，Todoist 描述失实。
- **"Hermes Agent 有 SOUL.md"**：SOUL.md 是 **OpenClaw** 的工作区文件约定，材料混淆了两个项目。

**对 Echo 的三条实操影响**：
1. **协议红线**：Khoj/Karakeep/Vikunja/Odysseus/Trilium 均为 **AGPL-3.0**——借鉴交互与架构没问题，**复制代码会传染 Echo 的 Apache-2.0**，只能看不能抄。Screenpipe 非传统开源，n8n 是 fair-code，同理。
2. **对标竞品更新**：个人 AI 赛道 2026 年的真实头部是 OpenClaw / Hermes Agent / Odysseus / QwenPaw（均为"执行型 Agent"）+ Khoj（知识库型）。Echo 的"不执行、只记忆-整理-提醒-陪伴"定位在头部产品中**仍是空位**，差异化判断成立。
3. **Letta 教训**：连 24k★ 的项目也会砍掉 server 主线。ADR-008 的"目录账本始终是完整真相源"逃生通道设计是对的——任何第三方引擎（含 mem0）都可弃，自有 schema 不能弃。

**教训**：外部调研材料进入决策前，项目存在性、star 数、活跃度、协议都需人工核实——本报告 1.2/1.3 的采纳判断只基于论点本身，不基于这些项目。

## 二、值得精读的开源项目（均经 2026-09-04 核验，按用途分级）

| 项目 | 用途 | 何时读 |
|---|---|---|
| **Khoj**（37.1k★, AGPL） | 最接近的成熟竞品：知识库+automations+通知+多端。重点看它的 automation 触发模型和"个人上下文"注入方式 | 做 T28 打扰预算前 |
| **Hindsight**（22.3k★, MIT） | 时间感知记忆检索（semantic+keyword+graph+temporal 联合检索）。与 T30 时间有效期同方向，精读其内部数据模型 | 做 T30 前 |
| **Karakeep**（28.8k★, AGPL） | Capture/Inbox 体验标杆（bookmark-everything、AI tagging、网页存档）。T7 投递箱视图参考 | 做 T7 前 |
| **Memos**（62.8k★, MIT） | 快速记录时间线交互（单框输入、时间流展示） | 做 T29 Today 页前 |
| **GBrain**（29.5k★, MIT） | Garry Tan 的 agent 记忆系统：Markdown-in-Git 为真相源→知识图谱。看它"记忆对用户完全透明可审计"的设计如何反哺 T30 记忆审计 | 做 T30 前（次优先） |
| **Open WebUI**（~151k★） | 趋势验证：persistent memory / calendar / automations 已成个人 AI 产品标配——确认本方向正确性 | 保持关注 |
| Second-Me（15.7k★） | 产品理念参考（"AI 像我" vs Echo 的"AI 懂我"——后者才是第二大脑，前者是数字分身，边界清晰） | 不急 |
| Screenpipe（21.4k★, source-available） | 桌面端"选择性屏幕记忆"远期参考；注意其许可为个人非商用免费 | 远期 |
| Letta（24.6k★, server 已归档） | sleep-time compute（Echo reflect 已参考）；core/archival 分层记忆教科书。**只读概念，不可当可部署底座** | 不急 |

### 对标观察（执行型 Agent 头部，定位不同但需持续跟踪）

以下均核验属实，2026 年个人 AI 赛道的真实热度集中于此。它们是"替用户执行"的 Agent；Echo 是"不执行、只记忆-整理-提醒-陪伴"，正面冲突小，但它们的**通道接入、主动性设计、记忆方案**值得跟踪：

- **OpenClaw**（openclaw/openclaw）：设备常驻 + 现有 IM 渠道接入的标杆；SOUL.md/IDENTITY.md 人格文件约定已成为社区通用模式（可借鉴到 T18 人格系统的文件化设计）
- **Hermes Agent**（NousResearch）：自进化 agent + Skills Hub 生态，数月 ~188k★
- **Odysseus**（odysseus-dev, 86.8k★, AGPL）：PewDiePie 的自托管 AI 工作台，chat/agents/notes/tasks/calendar 一体
- **QwenPaw**（agentscope-ai, 34.9k★, Apache-2.0）：阿里出品，本地优先+10 IM 渠道+ReMe 三层记忆+Tauri 桌面——**与 Echo 形态最接近的对标**，尤其看它的钉钉/飞书通道实现和 ReMe 记忆分层
- Leon（17.5k★, MIT）：四大支柱（工具/上下文/记忆/执行）框架化设计

## 三、产品哲学收编

材料中值得直接吸收进产品叙事的三个表述（已体现在 ADR-009 与 TASKS 新卡）：

1. **Echo 做的不是"会记忆的聊天机器人"，是 Personal State OS**——核心循环是 Remember → Understand → Track → **Resurface**（知道什么时候该把什么事带回你的意识）。Resurface 是第四项也是 Echo 最有特色的一项，对应 T27/T28。
2. **信任是一次性的**：事务轨（提醒/待办）永不漏发是信任的生命线；主动性失控一次（骚扰），用户关通知，产品即死。这是 ADR-009 的立法依据。
3. **"我不需要什么都记住，因为 Echo 替我记住"**——记忆审计（T30）与意图时间线（T27 远期）是这句话的产品化出口。

## 四、变更清单（本次调研直接产出）

- `docs/adr.md`：新增 **ADR-009 记忆双轨制 + 主动打扰预算**
- `TASKS.md`：新增 T27（意图追踪）/ T28（打扰预算）/ T29（Today 页）/ T30（记忆时间有效期+审计）/ T31（MCP server）/ T32（iOS 快捷指令）；T18/T30 补充经核验的参考项目
- 本报告
- **2026-09-04 追加**：材料中约 40 个开源项目已逐仓联网核验（GitHub 页面抓取 + 搜索交叉查证），结果与协议红线见 1.4——七成属实、三成查无实据或描述失实；据此修订 1.3 不采纳理由、重写第二章精读与对标清单
