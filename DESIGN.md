# Echo — 个人第二大脑 · 设计蓝图（V0.x 历史存档）

> 一个私有化、自托管的"私人助理 + 第二大脑"：越聊越懂你，帮你记事、规划、主动提醒。
> 你是"皇上"，它是"太监总管"——不替你干活，但一切为你打理。

> ⚠️ **本文档是 V0.1–V0.x 时期的设计蓝图，保留作历史存档。**
> 1.0 重构（2026-09）后，现行文档：架构 → [docs/architecture.md](docs/architecture.md) · 决策记录 → [docs/adr.md](docs/adr.md) · 部署 → [docs/deploy.md](docs/deploy.md) · 配置 → [docs/config.md](docs/config.md)。
> 本文中与 1.0 冲突的部分（记忆自研唯一方案、requirements.txt、echo/ 平铺布局等）以 docs/adr.md 为准。

---

## 1. 愿景与边界

**做什么：**
- 永久记忆：对话中自动抽取事实/偏好/计划，长期积累用户画像
- 待办与规划：对话即录入，支持完成/延后/到期提醒
- 碎片投递：截图/图片/一段文字丢给它，自动理解、存档、生成待办
- 主动发起：按时间表（早安简报/晚间复盘）主动推送消息
- 情绪陪伴：回复携带情绪标签（V1.0 接虚拟形象/动画）

**不做什么：**
- 不替用户执行外部任务（不是 RPA/自动化执行器）
- 不做多用户 SaaS（单用户多设备，按私有应用设计，避免过度设计）

---

## 2. 总体架构

```
┌─ 接入层（薄客户端，零业务逻辑）───────────────────────────────┐
│  Web/PWA │ 桌面壳(Tauri v2 ✅) │ 手机App(后续) │ 微信(后续)   │
│  客户端只填「后端地址 + 令牌」，模型等配置在页面里改            │
└───────────┬──────────────────────┬────────────────────┘
            │ 统一 REST + SSE       │ WebSocket 长连（主动推送直达客户端，
            │ (OpenAPI 契约)        │  原生通知；不再依赖第三方推送 App）
┌───────────▼──────────────────────▼────────────────────┐
│  Echo 服务层（唯一业务大脑，Docker 单镜像）              │
│  对话编排 │ 记忆引擎 │ 任务引擎 │ 触发器 │ WS广播 │ 配置API │
└───┬──────────────┬───────────────┬────────────────────┘
    │元数据接口      │向量接口        │文件接口
┌───▼─────┐   ┌────▼──────┐   ┌────▼─────────┐
│ SQLite  │   │ 内置向量库  │   │ 本地目录      │
│ (可换PG) │   │ (可换LanceDB│   │ (可换S3/OSS) │
│          │   │  /Qdrant)  │   │              │
└─────────┘   └───────────┘   └──────────────┘
```

**两条铁律：**
1. 所有客户端不含业务逻辑——加新端 = 写新 UI 壳
2. 三个存储后端是接口不是实现——换存储 = 改配置

**部署档位（信任分级，一份 `config.yaml` 决定）：**
| 档位 | 服务 | 存储 | 适合 |
|---|---|---|---|
| 全本地 | 本机 | 全在本地目录 | 隐私优先，配 Litestream 云备份 |
| 混合 | 云服务器 | 存储指向 NAS/对象存储 | 手机随时可达 |
| 全云 | 云服务器 | 云盘 + 对象存储 | 省心 |

---

## 3. 关键决策记录（已调研核验）

| 决策 | 选择 | 理由 | 逃生通道 |
|---|---|---|---|
| 形态 | 后端服务 + 多载体薄客户端（Web ✅ / 桌面 Tauri v2 ✅） | 截图投递+主动推送天然多端；客户端只填地址+令牌 | API 契约固定，随便加端 |
| 元数据 | SQLite + WAL | 30 年约百万行，远低于 281TB 上限；目录即备份 | SQLAlchemy + 可移植 SQL，可换 PG |
| 向量 | 内置（numpy 暴力检索 + FTS5 关键词回退） | 个人规模 10 万向量内暴力检索 <10ms，零原生依赖 | `VectorStore` 接口，可换 LanceDB/Qdrant |
| 记忆 | 参考 mem0 两阶段（抽取+合并）自研 | mem0 思路优秀但作为库嵌入限制自由度；自研管线约 300 行且完全可控 | prompt 与管线独立成模块 |
| LLM | OpenAI 兼容 SDK + base_url 可配，页面可改 | GLM/DeepSeek/Ollama 全兼容，不锁一家 | 纯配置切换 |
| 桌面壳 | **Tauri v2**（Rust+系统WebView2，正式路线） | 比 Electron 省内存/体积一个量级；托盘/原生通知/单实例插件齐全 | Electron 备选（壳薄可换） |
| 推送 | **WebSocket 直达客户端**（`/ws`）+ 原生通知 | 推送对象就是用户正在用的载体，不装第三方 App | ntfy/Bark 降级为可选转发；离线场景后续 Web Push |
| 配置 | `GET/PUT /api/config`，页面可编辑持久化回 YAML | 用户可在任意客户端改模型/人设/触发器 | api_key 只写不回显；env 覆盖值不落盘 |
| 微信入口 | 企微自建应用（后续） | 官方 API 合规无封号风险；个人微信协议方案有风险 | 渠道适配器模式 |
| 虚拟形象 | pixi-live2d-display（V1.0） | MIT，个人使用免费 | 情绪标签协议已预留 |

**性能核验结论（2026-09 调研）：**
- SQLite WAL：多 GB 级生产验证充分，单写者对个人并发无影响
- LanceDB（如切换）：百万向量 P50 20-25ms；个人规模暴力检索即可
- mem0 式管线：p95 ~1.4s，故**抽取放后台任务、用小模型**，用户零等待
- PixiJS v8：WebGPU/WebGL，万级精灵 60fps，单个 Live2D 模型无压力

---

## 4. 数据模型

```
sessions(id, title, created_at, updated_at)
messages(id, session_id→, role: user|assistant|system, content,
         emotion, attachments:json, meta:json, created_at)
memories(id, kind: fact|profile|episode, content, source_message_id→,
         embedding:blob, active:bool, created_at, updated_at)
tasks(id, title, notes, status: open|done|dropped,
      due_at, snoozed_until, priority:int, created_from_message_id→,
      created_at, updated_at, completed_at)
attachments(id=sha256, mime, size, path, created_at)
devices(id, name, token_hash, created_at, last_active_at)   -- 预留：多设备令牌
memories_fts(fts5)                                          -- 关键词回退检索
```

**记忆三层（参考 mem0/Letta）：**
| 层 | kind | 说明 | 注入策略 |
|---|---|---|---|
| 原始记录 | messages | 对话原文，只增不改 | 滚动窗口最近 20 条 |
| 画像 | profile | 稳定偏好/特质（"喜欢周末徒步"） | 每次对话全量注入 |
| 事实/情景 | fact / episode | 具体事件、计划、碎片素材 | 向量/关键词检索 top-k 注入 |

---

## 5. 记忆管线

```
用户消息 ──┬─ 主模型流式回复（前台，可带工具调用）
           └─ 后台异步任务：
                1. 抽取：小模型从最近对话提取候选记忆 JSON
                2. 合并：每条候选拿回相似旧记忆(top3)，
                   小模型裁决 ADD / UPDATE / DELETE / NONE
                3. 写库 + 建索引（向量 blob + FTS bigram）
                4. 超过 1 万条时重建向量缓存（预留 LanceDB 索引切换点）
```

FTS 中文处理：CJK 字符二元组（bigram）分词，查询同变换，保证中文关键词可召回。

### 5.1 成熟智能体模式落地（2026-09 二轮优化）

| 来源模式 | 在 Echo 中的实现 |
|---|---|
| [MemGPT/Letta 记忆自编辑](https://arxiv.org/abs/2310.08560) | 智能体获得 `remember` / `recall` / `forget` 三个工具，可在对话中主动读写长期记忆，而不只依赖后台抽取 |
| [Generative Agents 检索打分](https://arxiv.org/abs/2304.03442) | 记忆检索 = 0.6×相关度 + 0.25×时近性(7天半衰期) + 0.15×重要性；重要性在抽取时由 LLM 评 1-10 分 |
| [Anthropic 上下文压缩](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents) | 会话超过阈值(默认40条)时，后台把检索窗口外的旧消息连同旧摘要压缩成滚动摘要，注入 system prompt |
| [Letta 睡眠时计算](https://www.letta.com/blog/sleep-time-compute) | `memory_reflection` 触发风格：定期让模型反思记忆库——合并重复、清退过时、沉淀高层洞察（新 profile 记忆） |
| [Anthropic 工具设计规范](https://www.anthropic.com/engineering/writing-tools-for-agents) | 工具描述带"何时调用+示例"，明确正反边界（如 remember 注明"系统会自动抽取，只在重要时用"防滥用） |
| 思考型模型适配（GLM-5.3 强制思考） | thinking 分级：主对话 `llm.thinking`、内部调用 `utility_thinking`（默认 low）；全部调用不设 max_tokens 上限（思考 token 占配额会致正文为空）；不支持的端点自动降级 |
| 工业级 LLM 网关 | 瞬时错误(限流/超时/5xx)指数退避重试；进程内 token 用量统计（设置页可见）；流式 usage 采集（不支持时字符估算） |
| 碎片投递·链接 | 消息含 URL 自动抓取(httpx+trafilatura, 朴素抽取兜底)→低档摘要→存情景记忆→注入对话上下文（"发个链接给他记住"场景） |
| 端点与嵌入解耦 | LLM 走 GLM Coding Plan 端点 `/api/coding/paas/v4`（OpenAI 兼容，套餐额度）；embedding 走局域网 Ollama `qwen3-embedding:0.6b`(1024维)——模型/算力/存储三者独立可换。换嵌入模型后启动巡检自动重嵌，历史记忆的向量缺失也会自动补齐（T58）；`scripts/reembed.py` 只在想立即完成/全量重建时手动跑 |
| 页面可编辑配置 | `GET/PUT /api/config`：白名单分区(llm/embedding/persona/memory/triggers/push)可在线改，api_key 脱敏返回、留空=保留原值，落盘 YAML |

---

## 6. 对话编排与消息协议

**上下文组装（每次请求）：**
```
system = 人设(可配) + 输出协议(情绪标签) + 当前时间
       + [长期画像] + [相关记忆 top-k] + [当前待办摘要]
history = 会话最近 N 条（可配）
```

**工具（function calling，可扩展）：**
- `create_task(title, notes?, due_at?)`
- `list_tasks(status?)`
- `update_task(id, status?, due_at?, snooze_days?)`

**SSE 事件协议（传输层无关，小程序可换 WebSocket 承载同一事件流）：**
```jsonc
{"type":"session","session_id":"..."}
{"type":"delta","text":"流式文本片段"}
{"type":"tool","name":"create_task","result":{...}}
{"type":"emotion","emotion":"happy"}     // V1.0 虚拟形象驱动信号
{"type":"done","message_id":"...","content":"完整回复(已去除情绪标签)"}
{"type":"error","message":"..."}
```

**情绪协议：** 模型被要求在回复末尾输出 `[[emotion:标签]]`，后端剥离后以独立事件下发。标签集合：happy/calm/excited/concerned/playful/proud/neutral。

**多模态：** 附件为图片且配置了 `vision_model` 时，用户消息自动组装为 OpenAI 多模态 content 数组（base64 内联），实现"发截图→理解→记事→建待办"。

---

## 7. 触发器系统（主动发起）

```
每 30s 扫描 config.triggers：
  daily 类型 → 到点且今日未触发 → 激活
激活流程：组装上下文(今日/逾期待办+近期记忆)
  → LLM 生成主动消息 → 写入"Echo提醒"会话 → PushProvider 推送摘要
内置风格：morning_brief / evening_review / custom prompt
触发状态持久化于 data/triggers_state.json（重启不重复触发）
```

---

## 8. 认证与多端预留

- V0.1：`auth.tokens` 配置列表，Bearer Token 校验；空列表 = 本地模式免认证
- 已建 `devices` 表，后续多设备 = 发 token + 记录 last_active
- 手机端三个选项（PWA / 小程序 / 企微聊天）均只需新客户端：
  - PWA：Web Push（iOS 16.4+ / Android 均支持）
  - 小程序：不支持 SSE → 网关加 WebSocket 适配器搬同一事件流
  - 企微：渠道适配器转发消息到 `/api/chat`

## 9. 安全

- 默认只监听 127.0.0.1；对外暴露必须配置 auth.tokens
- API Key 支持环境变量注入（ECHO_LLM_API_KEY），不入库
- 附件内容寻址（sha256），换存储后端引用不断链

---

## 10. 路线图

| 版本 | 内容 | 状态 |
|---|---|---|
| V0.1 | 对话+流式、记忆抽取/检索、待办工具、图片投递(视觉)、Web 客户端、触发器骨架+推送 | ✅ 交付 |
| V0.1.1 | 夯实：修 7 项缺陷(含记忆抽取从未生效的生产 bug)、补测试、附件白名单 | ✅ 2026-09-02 |
| V0.2 | 智能体增强：思考型模型适配、记忆三维评分(相关度/时近性/重要性)、睡眠反思、会话摘要 | ✅ 2026-09-02 |
| V0.3 | **桌面端 + 主动推送 + 页面化配置**：Tauri v2 壳(托盘/原生通知/单实例)、`/ws` 推送通道、`GET/PUT /api/config`、首次引导、CORS+PNA 多源放行 | ✅ 2026-09-03 |
| V0.3.1 | **桌宠模式**：透明置顶形象窗(浮动动画/待办常显/WS 气泡/点击唤起主窗)、形象上传(宠物照片)存 `persona.avatar_id` 全端同步、托盘勾选切换 | ✅ 2026-09-03 |
| V0.3.2 | **桌宠精灵表动画(hatch-pet 同路线)**：`persona.pet_sheet_id+pet_meta`、运行时状态机(idle 循环/click 单次/drag 拖拽)、素材管线 `tools/make_pet_sheet.py`(视频→抽帧→rembg/色键抠透明→对齐→图集+json) | ✅ 2026-09-03 |
| V0.4 | 待办视图打磨（日/周计划）、延后策略、每日计划生成 | ⬜ |
| V0.5 | 主动触发完善（久违话题召回、待办到期推送） | ⬜ |
| V0.6 | 链接抓取存档、碎片投递箱视图、手机投递通道 | ⬜ |
| V0.7 | 手机 App（复用同一后端与页面逻辑） | ⬜ |
| V1.0 | 人格系统 + Live2D 形象 + 情绪动画 | ⬜ |
| V1.x | LanceDB/PG 存储切换、微信企微渠道、Litestream 备份、Web Push 离线推送、Tauri 自动开机启动 | ⬜ |

任务拆解见 [TASKS.md](TASKS.md)。

---

## 11. 目录结构

```
Echo/
├── DESIGN.md               # 本文档
├── TASKS.md                # 后续版本任务卡(自取自做)
├── README.md
├── config.example.yaml     # 配置模板（复制为 config.yaml）
├── requirements.txt / requirements-dev.txt / pytest.ini
├── main.py                 # 入口
├── Dockerfile / docker-compose.yml / .dockerignore
├── echo/
│   ├── config.py           # 配置加载(env 覆盖) + 页面可编辑(public_dict/apply_edit/save)
│   ├── db.py               # 引擎(WAL)+模型+FTS
│   ├── llm.py              # LLM 网关(OpenAI 兼容，流式+工具+视觉+嵌入+思考分级)
│   ├── memory.py           # 记忆引擎(抽取/合并/三维评分检索/睡眠反思)
│   ├── chat.py             # 对话编排(上下文/工具循环/SSE)
│   ├── scheduler.py        # 触发器循环(成功后落状态, WS 广播)
│   ├── push.py             # ntfy/bark 可选转发
│   ├── ws.py               # WebSocket 推送通道(Hub 广播+心跳+token 认证)
│   └── api.py              # FastAPI 路由+认证+/api/config+/ws+静态托管
├── web/                    # 薄客户端(浏览器/Tauri 共用; 后端地址可配+WS+配置编辑器)
├── desktop/                # Tauri v2 壳(托盘/关窗隐藏/单实例/原生通知; 零业务逻辑)
│   ├── package.json        # npm run dev / build
│   ├── make_icon.py        # 图标源图生成
│   └── src-tauri/          # Rust 壳 + tauri.conf.json + icons/
└── tests/                  # pytest: 纯函数/记忆管线/对话编排/API/WS/配置
```

---

## 13. 开源生态调研与选型核验（2026-09-02）

**记忆框架** —— 结论：维持"参考 mem0 思路自研管线"，不引入外部依赖。

| 框架 | 许可证 | 定位 | 结论 |
|---|---|---|---|
| [mem0](https://github.com/mem0ai/mem0) | Apache-2.0 | 抽取+合并两阶段，最务实 | ✅ 已复刻其思路；作为库嵌入限制自由度 |
| [Letta](https://github.com/letta-ai/letta) (MemGPT) | Apache-2.0 | LLM 自编辑记忆的完整 agent 框架 | ❌ 太重，与"单服务单用户"架构冲突 |
| [Zep](https://github.com/getzep/zep) / Graphiti | Apache-2.0 | 时序知识图谱，LongMemEval 最强 | ⏸ 远期备选（需 Neo4j） |
| [MemOS](https://github.com/MemTensor/MemOS) | Apache-2.0 | "记忆操作系统"，MemCube 抽象 | ⏸ 观望（研究向） |

**同类产品** —— 只借鉴不 fork：

| 项目 | 许可证 | 借鉴点 |
|---|---|---|
| [Khoj](https://github.com/khoj-ai/khoj)（最成熟的自托管第二大脑） | **AGPL-3.0** | Obsidian/本地文件接入、custom agents 思路；**AGPL 传染 → 只读思路不抄码** |
| [Open WebUI](https://github.com/open-webui/open-webui) | BSD-3(品牌条款) | Tools/Functions 插件模型、内置记忆开关的产品化细节 |
| [LobeChat](https://github.com/lobehub/lobe-chat) | MIT(附加条款) | 多供应商 UI、插件市场；产品形态是"通用聊天平台"，与私人伴侣差异大 |
| [screenpipe](https://github.com/screenpipe/screenpipe) | **source-available** | 24/7 屏幕 OCR 采集+本地索引；V0.4+ 桌面采集通道候选，商用需看许可 |
| [Open-LLM-VTuber](https://github.com/Open-LLM-VTuber/Open-LLM-VTuber) | MIT | **V1.0 直接参考**：Live2D 桌面伴侣(LLM+TTS+ASR+屏幕感知)的完整实现 |

**虚拟形象双路线（V1.0 前再定）**：
- 互动模型路线：`pixi-live2d-display`(MIT) 加载 Live2D 模型，情绪事件驱动表情/动作 —— 已在情绪协议预留接口
- 照片驱动路线：LivePortrait 等单图驱动动画（宠物照片→会动的形象），生成预渲染素材后仍走情绪事件协议

**桌宠双模式调研与落地（2026-09-02）**：
- **内置宠物素材**：选定 [tonybaloney/vscode-pets](https://github.com/tonybaloney/vscode-pets)（MIT，VS Code 装机量最大的桌宠扩展）。素材形态为「每动作一个 8fps 透明 GIF」，`tools/build_builtin_pets.py` 抽帧→跨动作联合 bbox 对齐（NEAREST 保像素风）→复用 `pet.sheet.pack` 打包成与自定义宠物同一格式的多行精灵表+pet.json，运行时零特判。**许可红线**：其 dog 系列为 CC BY-ND 4.0（禁演绎，拼表即改编）不收录；cat 素材作者要求闭源分发也不收录。备选：shimeji 系（素材版权混杂）、bongocat（键盘联动方向不同）。
- **跟随鼠标**：参考 Shimeji「chase mouse」与 [clawd-buddy](https://github.com/bestxiangest/clawd-buddy) 的跟随实现，落地方案 = JS 100ms 轮询：新增 Rust 命令 `get_cursor_pos`（JS 拿不到屏幕外光标）+ `outerPosition` → 距离驱动动作切换（近 idle/远 run、朝向 scaleX 翻转）、`setPosition` 分步挪窗；拖拽时暂停，开关按设备存 localStorage。
- **自定义管线（2026-09-04 改版）**：照片→AI 图生视频→上传→抽帧抠图→同一精灵表格式；静态图选项已从页面移除（`/api/pet/avatar` 端点保留仅作兼容）。自制流程 = 用户拿自己照片+页面三动作提示词（待机/走路/互动）去图生视频平台分别生成白底视频，按动作分别上传：原始视频落盘 `data/pet_custom/<action>.<ext>`，每次上传全量重建——`pet.sheet.process_multi` 跨动作联合 bbox 归一（同一地平线/同一比例，混拼不抖动），固定行序 idle→walk→click；**idle 必选**（缺待机只存视频不生效，防止半成品冻结桌宠）；`DELETE /api/pet/video` 支持删单动作重建或全清回退。两种模式最终都收敛到 `pet_meta` 状态机，引擎只有一套。
- **抠图与 ffmpeg（2026-09-04 踩坑）**：白底色键会误伤白毛宠物（本次实测：白毛狗被抠烂+背景残渣），实际素材必须走 rembg AI 抠图。新版 rembg `remove()` 默认模型已改为 bria-rmbg-2.0（**1.02GB**，请求路径触发下载会超时）——管线中统一 `_rembg_session_cached()` 固定 u2net（~168MB，抠毛发质量足够，hatch-pet 同款）。ffmpeg 查找顺序 PATH→`ECHO_FFMPEG`→`tools/ffmpeg/` 便携版（国内镜像单文件 81MB，见 tools/ffmpeg/README.md）；rembg/onnxruntime 不进默认依赖（重构精简版 pet extra 只含 Pillow），本机 venv 已装，缺装时自动降级色键。
- **四动作交互模型（2026-09-04 二轮，用户反馈驱动）**：`ACTION_ORDER = idle→wander→run→click`。① 待机（必选，平时循环）；② 悠闲漫步 wander——每 20-60s 随机触发一次，在锚点 60-160px 范围内走出去再走回来（-window.setPosition 分步挪+朝向翻转），跟随/拖拽时自动让路；③ 跑步 run——🐾跟随鼠标时使用，远距离切跑（步长 40px/100ms），近距离慢速；④ 互动 click——单击宠物播放（无素材则晃动示意，**不再弹主窗**）。移动类动作统一回退链 run↔walk↔wander（兼容旧 walk 素材）。操作条精简为 💬+🐾 两个、竖排在形象左侧不遮挡（🗗 与托盘功能重复被移除）；Rust 穿透判定区把形象+操作条合并为一个大区（消灭区间死区导致的按钮闪烁/点空），操作条离开 600ms 才隐藏。单击不弹窗、双击=快速记待办（纯本地，不经 AI）。移动类提示词统一"侧面视角+跑步机式原地运动（无前后位移）+体型恒定+首尾衔接"写法，防"往前走/忽大忽小"。
- **图生视频提示词模板**（2026-09-04，设置页内置 待机/互动/走路 三动作预设，`web/js/ui/settings.js` PET_PROMPTS）：综合四来源——阿里云万相官方指南「图生视频=运动+运镜，固定镜头需显式声明」（help.aliyun.com/zh/model-studio/text-to-video-prompt）；即梦 Seedance 提示词技能「动作写慢写连续、运镜写稳写简单、必加稳定/不变形词、不写剧烈复杂」（github.com/dexhunter/seedance2-skill）；可灵提示词框架「运镜与主体动作分开描述」；hatch-pet SKILL.md「身份锁(毛色/五官/体型/剪影全程不变) + 动效只靠身体表现，禁速度线/残影/投影/特效」。落地为【角色】【动作】【镜头】【画面】【时长】五段式，负面约束全部并入【画面】。

**记忆基准参考**：LongMemEval 上 Zep ~64% vs mem0 ~49%（[Particula 实测](https://particula.tech/blog/agent-memory-frameworks-tested-mem0-zep-letta-cognee-2026)）；各框架基准存在[公开争议](https://www.reddit.com/r/LocalLLaMA/comments/1mon8it/woah_letta_vs_mem0_for_ai_memory_nerds/)，选型以架构契合度优先。

---

## 14. V0.1.1 修复记录（2026-09-02，49 个测试护航）

**必修 bug：**
1. **记忆抽取从未生效（生产 bug）**：`EXTRACT_SYSTEM` 模板内 JSON 示例的花括号被 `.format()` 当占位符，抛 KeyError 被 except 吞掉 → 抽取全挂。修复：示例花括号转义（memory.py）
2. 每轮对话用户消息重复进上下文：用户消息持久化移入 `stream_chat`，取历史先于落库（api.py/chat.py）
3. 前端 `esc()` 不转义引号 → 属性 XSS（app.js，全量转义 `& < > " '`）
4. 附件 Content-Type 未校验 → 存储型 XSS；白名单 图片(排除 SVG)/txt/pdf + `nosniff`（api.py）
5. ntfy 中文标题 latin-1 编码失败 → 推送静默失败；非 ASCII 标题 URL 编码（push.py）
6. 多轮工具循环中间轮文本被末轮覆盖 → 逐轮累积（chat.py）
7. SSE 中断/异常时助手回复不落库 → finally 兜底持久化部分回复（meta.interrupted 标记）（chat.py）

**高优先级加固：**
- 后台抽取任务持引用防 GC + 抽取管线 asyncio.Lock 防并发重复记忆（chat.py/memory.py）
- 触发器改为成功后落状态 + 失败 10 分钟退避，不再"失败即丢当天"（scheduler.py）
- 同秒完成的对话 user→assistant 排序 +1s 保证（chat.py）
- 空附件/未知文件 400/404、配置化 `.dockerignore`（api.py）

**测试**：`tests/` 49 例（纯函数/记忆管线/对话编排/API 集成），FakeGateway 脚本化回放，无需真实 LLM。

---

## 12. 参考

- SQLite limits/WAL: https://sqlite.org/limits.html · https://www.sqlite.org/wal.html
- mem0: https://github.com/mem0ai/mem0 · 论文 https://arxiv.org/html/2504.19413v1
- LanceDB: https://docs.lancedb.com/performance
- Tauri: https://tauri.app · pixi-live2d-display: https://github.com/guansss/pixi-live2d-display
- Litestream: https://litestream.io · ntfy: https://ntfy.sh
