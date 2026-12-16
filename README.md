# Echo · 个人第二大脑

<p align="center"><img src="web/assets/icon-512.png" width="120" alt="Echo"></p>

<p><strong>私有化、自托管的 AI 伙伴：越聊越懂你。永久记忆 · 待办规划 · 主动提醒 · 碎片投递。</strong></p>

<p align="center">
  <a href="https://github.com/tuxinlab/Echo/actions/workflows/ci.yml"><img src="https://github.com/tuxinlab/Echo/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License: Apache-2.0"></a>
  <a href="https://github.com/tuxinlab/Echo/releases"><img src="https://img.shields.io/github/v/release/tuxinlab/Echo" alt="Release"></a>
</p>


有趣的比喻：你是"皇上"，它是"太监总管"——不替你干活，但一切为你打理。

**为什么叫 Echo**——小时候对着山谷喊话，喊出去的声音隔一会儿会传回来。Echo 就是你的那道山谷：久违的话题、搁下的念头、快到期的事——说过的，总会在合适的时刻轻轻回到耳边。

[English](README.en.md)

## 它能做什么

- 💬 **流式对话** —— 任何 OpenAI 兼容端点（GLM / DeepSeek / Ollama…），模型页存多家供应商档案随点随切；助手回复 Markdown 渲染、生成可中途停止；深色/浅色主题一键切换
- 🧠 **永久记忆** —— 对话自动沉淀事实/偏好/碎片；语义召回 + 中文关键词双通道；双时态可追溯（"以前喜欢、现在不喜欢"取代留档不删除，记忆可确认/存疑/修正/跳回来源对话，低置信记忆自动带"未确认"标记）；接入 [mem0](https://github.com/mem0ai/mem0) 语义大脑（可选），不接入则用内置引擎，零额外依赖
- 💭 **意图生命周期** —— "曾想过做什么"单独栖息：反复提起的意向会被记住，放下两次就不再催你（审计页可一键复活）；搁置太久自动降级；Echo 会在合适的时机轻声问一句"还想做吗"
- ✅ **待办规划** —— 对话即录入（工具调用），完成 / 延后 / 到期 / 优先级全支持；日/周/全部三视图；延后一键选预设（明天 / 3 天 / 周末 / 下周一），连延多次红标点名；✨ AI 日计划——LLM 从当天待办与高提及意图里挑出今天最值得做的 ≤3 件事并写回优先级
- 📅 **日程/时间事实** —— 生日、例会、汇报这类"世界的时间"与待办分轨管理（事件没有完成/延后语义，只有"下一次什么时候"）；对话即录入，也开放完整 REST（`GET/POST/PATCH/DELETE /api/events`）；支持每周/每月/每年循环（周期自动推进、月末贴齐）；当天主动点名提醒，今日面板近期日程一屏可见
- 🖼 **碎片投递** —— 截图 Ctrl+V 粘贴、拖拽、附件；配置视觉模型后"看图→记事→建待办"；链接自动抓正文生成摘要；投递箱视图一键转待办/丢弃
- ⏰ **主动性引擎** —— 到期/逾期待办与今日日程必达提醒(P0)、早安简报/晚间复盘(P1)、久违话题与意图复活回访(P2)；打扰预算分级(P0/P1/P2)+主动性等级 0-5 页面可调，主动消息全部落「Echo 提醒」会话可审计(ADR-009)；提醒看得见：到达即弹应用内横幅(右上角、10 秒收起、点开直达)，工作台「提醒」页签带历史与未读点；推送可选 ntfy / Bark 渠道直达手机；所有客户端离线时经浏览器 Web Push 系统通知兜底（可选依赖：源码安装 `uv sync --extra webpush`）
- 🏠 **首页（默认落地页）** —— 问好 + 万能输入框(说话 / 贴链接 / 拖截图都从这进)，一屏回答"现在该看什么"：今天真正要紧的三件事、近 7 天日程、它替你记着的东西(画像 / 注意力流向 / 卡住的想法)、还没处理的素材；右下角 Companion 常驻，悬停说话、点击进工作台
- 🌅 **对话** —— 会话侧栏 + 今日 / 提醒 / 待办 / 投递箱 / 记忆页签；「今日」面板六段式一屏：今天/逾期待办、近期日程、最近在想、未处理素材、很久以前的旧想法、连延多次的拖延点名
- 🐾 **桌宠（三模式）** —— **参数猫**（默认，推荐）：一只猫 = 一份 JSON 参数，前端 canvas 程序化渲染，**无任何素材文件**；7 个动作全是代码驱动（待机呼吸眨眼 / 走·跑·漫步 / 单击挥手 / 拖拽 / AI 干活时代打键盘）；5 只预设（小黑·大橘·暹罗·三花·奶牛）点选即用；**AI 可直接捏**（聊天说"换成大橘色异瞳"，或经 MCP 让外部 AI 捏）。另有 **内置素材**（6 只开源像素宠物，🐾跟随鼠标）与 **我的专属**（照片 + 图生视频，设置页内置五段式提示词，AI 也能代写）（可选依赖：`uv sync --extra pet`，仅素材管线需要 Pillow）
- 👀 **察言观色** —— 你输密码时桌宠自动 🙈 闭眼（Win32 + UIA 双层检测，覆盖浏览器密码框）；全屏游戏/看视频时提醒横幅自动静音（消息照常入库，不丢）；Echo 思考/调工具时桌宠显示「思考中…」并代打键盘
- 🖥 **桌面壳**（Tauri v2） —— 透明置顶无边框桌宠窗、智能点击穿透（只有形象/卡片区域可点）、关窗到托盘、单实例、全局快捷键 Alt+P、鼠标跟随、漫步；**开机自启**与**自动更新**（GitHub Releases 清单 + 流式 SHA-256 校验 + NSIS 静默安装）
- 🔌 **MCP 出口** —— 设置 →「运行状态 → 对外开放 (MCP)」开关一开（即时生效、自动写回 config.yaml，也可手改 `config.mcp.enabled`），任何 MCP 客户端（Claude Desktop / 其它 AI 前端）都能经 `/api/mcp` 复用 Echo 的能力：记/翻/删记忆、**浏览记忆库与驱动记忆生命周期**（确认/存疑/放下/复活/修改），看画像与近期趋势，查/建/改待办，日程增删查，**捏桌宠与写桌宠提示词**——15 个工具；与 Echo 对话共享同一份第二大脑接入配方（含 Claude Code 的使用指引）见 [docs/deploy.md](docs/deploy.md)。
- 🔒 **单用户多设备** —— Bearer Token 认证；本地模式免认证（免认证只对同源页面/桌面壳开放，跨端访问请配令牌）
- 📦 **零运维存储** —— SQLite(WAL) + 目录文件，备份 = 拷 `data/` 目录；数据永远属于你

## 快速开始

### 方式一：uv（推荐，Windows 双击 `run.bat` 即可）

```bash
# 安装 uv(独立工具, 不碰系统 Python/conda): https://docs.astral.sh/uv/
uv sync                 # 首次自动下载 Python 3.12 并安装依赖(锁定在 uv.lock, 全 wheel 无需编译器)
uv run python main.py   # 首次运行生成 config.yaml
```

填好 `config.yaml` 里的 `llm.api_key` 再启动（也可以先启动，到 设置 → 模型 里点预设填 Key），打开 http://127.0.0.1:8317

### 方式二：Docker

```bash
cp config.example.yaml config.yaml   # 填入 api_key 和 auth.tokens(见下)
docker compose up -d
```

`docker compose up -d` 默认拉取官方预构建镜像 `ghcr.io/tuxinlab/echo`（跟随 Release 发布，tag 有 `v1.2.0` / `v1.2` / `latest`）；想从源码构建，把 compose 里的 `image:` 注释掉、放开 `build: .` 即可。

端口默认只映射到宿主机 `127.0.0.1`；容器内监听 `0.0.0.0` 且未配 `auth.tokens` 时会**拒绝启动**（防止一份照抄的 compose 把你的第二大脑挂到网络上）。远程访问：在 `auth.tokens` 里配一个随机长令牌，客户端设置页填同一令牌，再自行决定改端口映射或经反向代理上 TLS。

### 安全模型（自托管须知）

- **默认**：只监听 `127.0.0.1`、无令牌，同机浏览器/桌面壳直接用；局域网内其他设备的网页无法跨站读写（同源互证）。
- **远程/公网**：必须配 `auth.tokens` 并上 TLS（反向代理）。令牌尽量走 `Authorization` 头；`?token=` 查询串会进反代日志。
- **链接抓取**：聊天里贴链接时服务端只抓公网站点；私网/内网地址默认拒绝（`ingest.allow_private` 可解禁，自担风险）。

### 模型配置（设置 → 模型，页面上点预设填 Key，随时切换）

模型页内置供应商预设目录，按国内 / 国外 / 本地分组，每家各存一份档案（base_url + Key + 模型），可同时保存、随点随切：

| 分组 | 预设 |
|---|---|
| 国内 | 智谱 GLM · Z.ai · DeepSeek · 通义千问·百炼 · Kimi |
| 国外 | OpenAI · Anthropic Claude · xAI Grok · Google Gemini · OpenRouter |
| 本地 | Ollama · LM Studio（本机端点免密钥） |

目录之外的任何 OpenAI 兼容端点走「自定义」；「从服务商获取」拉的是实时模型清单（预设只是常见默认值，服务商上新不用等 README 更新）。

向量检索（记忆语义召回）：推荐本地 Ollama（`qwen3-embedding` 等），或任何 OpenAI 兼容 embedding 端点；不配置则自动回退中文关键词检索（FTS5 bigram）。中途才配置的也不用补跑脚本：下次启动会自动为现行有效的历史记忆补齐向量（后台分批、日志可见进度；端点当时不可用则下次启动续跑）。

## 桌宠怎么用（三模式）

设置 → 桌宠，三选一，即点即切，互不影响：

| 模式 | 说明 | 适合 |
|---|---|---|
| **参数猫**（默认） | 一只猫 = 一份 JSON（毛色/花纹/异瞳/瞳孔/尾巴/圆胖度/斑点），canvas 实时渲染。5 只预设点选即用；**AI 能直接捏**——聊天里说「换成大橘色虎斑，圆一点，异瞳」即可热切换，也可经 MCP 让外部 AI 捏 | 想快速换个喜欢的猫、不想准备素材 |
| **内置素材** | 6 只开源像素宠物（小鸡 / 螃蟹 / 小狐狸 / 小马 / 熊猫 / 小黄鸭） | 喜欢像素风、开箱即用 |
| **我的专属** | 上传宠物照片 + 图生视频平台生成的视频，后台自动抽帧抠图、跨动作对齐合并成精灵表 | 想让自己的真实宠物上桌面 |

**参数猫的 7 个动作**：待机（呼吸眨眼）、走、跑、漫步、单击挥手、拖拽、AI 干活代打键盘——全是代码驱动，没有任何预绘素材，所以捏出来的每只猫都自带全部动作。

**素材路线的提示词**：设置页内置四个动作的五段式提示词（待机 / 漫步 / 跑步 / 互动），也可在聊天里说「帮我写一套橘猫打字的提示词」，由 AI 代写。视频生成仍推荐豆包 / 即梦 / 可灵，注意开「角色一致性」、动作幅度小、镜头固定。

**桌面端交互**：

| 操作 | 效果 |
|---|---|
| 单击宠物 | 播放互动动作 |
| 双击宠物 | 快速记一条待办（支持 `事情 @2026-09-10`） |
| 拖拽宠物 | 换位置，自动记住 |
| 右键宠物 | 菜单（关闭宠物） |
| 悬停形象 | 浮现操作条（唤起主窗 / 跟随鼠标） |
| **Alt+P** | 全局开关「跟随鼠标」 |

**托盘菜单**：显示主窗口 / 显示宠物 / 关闭宠物 / **开机自启** / **检查更新** / 退出。

**安装包**：不打 tag 也想直接用的话走[开发方式](#开发)跑源码；正式发布时 `v*` tag 会自动出 Windows NSIS 安装包（壳 + 内置后端 sidecar），挂在 GitHub Releases（https://github.com/tuxinlab/Echo/releases）。国内网络推荐直连镜像下载：https://tuxinlab.cn/echo-update/ （桌面端自动更新默认走 GitHub Releases，连不上 GitHub 或下载 CDN 超时时自动回退该镜像）。

**察言观色**（桌面端，自动生效，无需配置）：
- 你在任何地方输密码 → 猫 🙈 闭眼并停下动作
- 全屏游戏 / 看视频 → 提醒横幅静音（消息照常入库，回来还能看到未读点）
- Echo 思考 / 调工具 → 猫头顶显示「思考中…」并双爪代打

## 手机投递（看到好东西，随手丢给它）

**Android / 桌面 Chrome（PWA 分享目标）**：浏览器打开 Echo 首页 → 菜单「安装应用 / 添加到主屏幕」；之后任何 App 里点「分享 → Echo」，文字和链接会直接落进「Echo 提醒」会话（链接自动抓正文生成摘要，Echo 顺手帮你转待办）。首次分享会要求填一次后端地址与令牌，与网页端相同。注意：PWA 安装需要 HTTPS（或 localhost）。

**iOS（快捷指令配方，服务端零改动）**：
1. 快捷指令 App → 新建 → 打开「共享表单」开关（接收分享）；
2. 加动作「文本」拼接要投递的内容，或直接用共享输入；
3. 加动作「获取 URL 内容」→ 方法 `POST`，URL 填 `https://你的后端/api/attachments`，头部加 `Authorization: Bearer <你的令牌>`，请求体选「文件」（截图分享走这条）；
4. 纯文字/链接可改为 `POST /api/chat`，JSON 体 `{"content": "..."}`（同样带头部令牌）；
5. 命名为「存入 Echo」，分享菜单里即出现。

## 记忆后端怎么选

| | `local`（默认） | `mem0` |
|---|---|---|
| 依赖 | 零（SQLite + numpy） | `mem0ai`（Qdrant 内嵌 + Ollama 客户端） |
| 语义抽取 | 内置中文两阶段管线（抽取+合并） | mem0 引擎 + 中文指令定制 |
| 检索 | 向量(暴力) + FTS + LIKE 三级 | mem0 向量召回 + 本地元数据重排 |
| 适合 | 极简部署、完全可控 | 想要 mem0 生态与持续演进 |

切换：`config.yaml` 里 `memory.backend: mem0`，然后跑一次迁移（改完需重启进程才换后端——后端在启动时构建，设置页里改这一项不会热生效）：

```bash
uv run python scripts/migrate_memories_to_mem0.py          # 自动备份 data/ → data_backup_before_mem0
```

不想要了改回 `local` 即可，目录账本一直在（两边双向同步）。

## 部署档位（信任分级，一份配置决定）

| 档位 | 后端跑在 | 数据在 | 适合 |
|---|---|---|---|
| 全本地 | 本机 | 本地 `data/` | 隐私优先，配网盘/Litestream 备份 |
| 混合 | 云服务器 | 指向 NAS/对象存储 | 手机随时可达 |
| 全云 | 云服务器 | 云盘 | 省心 |

客户端只填「后端地址 + 令牌」：浏览器开箱即用；Tauri 桌面壳见 [desktop/](desktop/)；手机浏览器/PWA 同样直连。

## 技术架构

### 技术栈

| 层 | 选型 |
|---|---|
| 后端 | Python 3.10–3.12 · FastAPI + Uvicorn（单进程异步，`python main.py` 即全部） |
| 存储 | SQLite（WAL）+ FTS5（bigram 中文分词）· SQLAlchemy 2.0 async + aiosqlite · `user_version` 迁移（现至 v10） |
| 记忆 | 内置 local 引擎（numpy 向量 + FTS + LIKE 三级检索）⇄ mem0（Qdrant local 模式），配置一处切换 |
| 模型网关 | 任何 OpenAI 兼容端点：流式 / 工具调用 / 视觉 / embedding；思考型模型（GLM-5.x）分级注入 `thinking`，端点不支持自动降级重试 |
| 前端 | 原生 ES Modules 零构建；SSE 对话流 + WebSocket 主动推送；PWA 可安装、Android 分享目标；桌宠参数猫为 canvas 2D 程序化渲染 |
| 桌面 | Tauri v2（Rust 壳：透明置顶 / 点击穿透 / 鼠标跟随 / 密码防窥 / 全屏静音 / 开机自启 / 自动更新 / NSIS 安装包） |
| 工具链 | uv 锁定依赖（uv.lock 全 wheel 免编译）· pytest + ruff · GitHub Actions（3.10/3.11/3.12 矩阵） |

### 分层（依赖严格单向向下 api → services → agent → memory/llm → db）

```
Web(原生 ES Modules, 零构建) │ Tauri v2 桌面壳 │ 手机浏览器/PWA   ← 客户端只填「后端地址+令牌」
        │ REST + SSE(对话流)          │ WebSocket(主动推送)
┌───────▼──────────────────────────────────────────────┐
│ api/       路由/鉴权/文件/静态托管(/api/*) + /api/mcp   │
│ services/  chat · tasks · events · ingest · triggers  │
│            planner(AI 日计划) · push(ntfy/Bark)        │
│            webpush(浏览器推送兜底)                      │
│ agent/     context 上下文组装 · tools 工具注册          │
│            loop AgentLoop · compaction 滚动压缩        │
│ memory/    local 引擎 ⇄ mem0 后端(工厂一处切换)         │
│ llm/       模型网关(流式/工具/视觉/embedding/思考适配)  │
│ db/        SQLAlchemy 模型 + user_version 迁移         │
└──────────────────────────────────────────────────────┘
```

### 一次对话的数据流

```
POST /api/chat (SSE)
 └─ 取历史窗口 → 消息含 URL? 抓正文+摘要落情景记忆
    → 组装 system: 人设+情绪协议+时间+会话滚动摘要
       + 长期画像 + 相关记忆(检索 top-k, 可信度加权) + 待办/日程摘要
    → AgentLoop: 模型流式 → 工具调用(记忆/待办/日程/图片/捏宠…) → 回填 → 再调模型(≤4轮)
    → 相位变化广播 agent_status(桌宠「思考中/用工具」演出, 推模型)
    → 情绪标签剥离 → assistant 落库(中断时部分文本兜底落库)
    → 后台: 记忆两阶段抽取(小模型抽取→LLM 合并裁决) + 会话滚动压缩
```

### 七类数据模型

Raw(原文消息) · Semantic(事实/偏好, 双时态+可信度) · Episodic(情景/碎片素材) · Intention(意向, 带生命周期) · Task(待办, 完成与延后语义) · Event(时间事实, 只有"下一次") · Inbox(投递箱待处理素材)

### 事件协议

- **SSE（对话）**：`session / delta / tool / emotion / status / done / error`（契约测试钉死，见 tests/test_local_mode_guard.py）
- **WebSocket（推送）**：`hello / trigger / task_due / change / config / agent_status` + ping-pong 心跳；主动消息均携带 `level` 与 `reason`（"为什么现在来找你"）；`change` 带变更表的 kinds（各视图就地刷新）；`config` = 配置热更新（换桌宠形象等多端即时生效）；`agent_status` = 干活相位 thinking / tool(+工具名) / idle（桌宠演出，相位变化才发）

### 存储

数据全在 `data/`，备份 = 拷目录：`echo.db`（元数据+FTS）、`files/`（附件，内容寻址 sha256）、`qdrant/`（mem0 向量库，local 模式无服务进程）、`triggers_state.json`（打扰预算账本）、`webpush_subscriptions.json`（Web Push 订阅）、`plan.json`（AI 日计划）。细节见 [docs/architecture.md](docs/architecture.md)。

## 项目结构

```
src/echo/
  api/        HTTP 接口层(FastAPI: 路由/鉴权/WS/静态托管)
  services/   业务编排(对话/任务/摄取/触发器/推送)
  agent/      智能体编排(上下文组装/工具注册/AgentLoop/滚动压缩)
  memory/     记忆层(local 引擎 + mem0 后端, 工厂切换)
  llm/        模型网关(流式/视觉/embedding/重试/thinking 适配)
  db/         SQLAlchemy 模型 + 引擎 + user_version 迁移
  pet/        桌宠: 参数猫 schema(design) + 提示词(prompts) + 素材管线(sheet/avatar, 可选 Pillow)
web/          薄客户端(原生 ES Modules, 零构建); param-pet.js 为参数猫 canvas 渲染器
desktop/      Tauri v2 桌面壳(Rust: tray/sidecar/hit_test/privacy/fullscreen/autostart/updater 分模块)
scripts/      一次性脚本(mem0 迁移 / 记忆重嵌入 / VAPID 密钥生成)
tools/        桌宠素材管线(视频→精灵表, 需 ffmpeg) · E2E 脚本(e2e_models.mjs) · 图标生成
tests/        pytest(fake 网关 + 真实 SQLite, 不触网)
docs/         架构/决策/部署/配置文档
```

## 开发

```bash
uv sync                                   # 含 dev 依赖
uv run pytest -q                          # 510 个测试, 不触网不花钱
uv run ruff check src tests main.py scripts tools
node tools/e2e_models.mjs                 # 无头 Chrome 端到端(隔离实例, 不碰真实配置)
```

桌面端：

```bash
cd desktop
npm install
npm run dev            # 开发(热重载)
npm run build          # 出 NSIS 安装包
cd src-tauri && cargo test && cargo clippy   # 壳的单元测试与静态检查
```

CI：GitHub Actions，Python 3.10/3.11/3.12 矩阵；桌面安装包由 `desktop.yml` 在 `v*` tag 上出包并发布 Release。

## 常见问题（Windows）

| 症状 | 原因与解法 |
|---|---|
| `running scripts is disabled` | PowerShell 执行策略挡了 Activate 脚本 → 直接用 `uv run`, 不需要激活 |
| `Microsoft Visual C++ 14.0 is required` | 某依赖没走 wheel 触发源码编译 → 本项目 uv.lock 全 wheel, 出现说明没按锁定文件装 |
| 控制台中文乱码/UnicodeEncodeError | GBK 控制台 → 已在入口自动切 UTF-8; 仍乱码用 `chcp 65001` |
| pip/uv 下载慢 | 配国内镜像: `[[index]]` 见 uv 文档, 或 pip 的 `global.index-url` |
| 端口被占 | `python main.py --port 8318` 随便换 |

## 隐私与边界

- 不做多用户 SaaS，按私有应用设计；所有数据在 `data/` 目录，删库=删全部
- 记忆/对话默认不出你的配置端点；`MEM0_TELEMETRY=FALSE` 已默认设置（mem0 遥测关闭）
- 不做 RPA/自动化执行器；它是"记事+提醒+陪伴"，不替你点按钮

## 参与贡献

- 开发环境、分层约定与提交规范见 [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md)；动手前建议先读 [docs/architecture.md](docs/architecture.md) 的分层与 [docs/adr.md](docs/adr.md) 的既有决策
- **安全问题请勿公开 issue**，按 [docs/SECURITY.md](docs/SECURITY.md) 私下报告
- 代码注释与文档以中文为主，issue 中英文都可以

## License

[Apache-2.0](LICENSE)
