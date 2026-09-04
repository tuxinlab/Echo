# Echo · 个人第二大脑

<p><strong>私有化、自托管的 AI 伙伴：越聊越懂你。永久记忆 · 待办规划 · 主动提醒 · 碎片投递。</strong></p>

你是"皇上"，它是"太监总管"——不替你干活，但一切为你打理。

[English](README.en.md) · 架构文档见 [docs/architecture.md](docs/architecture.md) · 决策记录见 [docs/adr.md](docs/adr.md)

## 它能做什么

- 💬 **流式对话** —— 任何 OpenAI 兼容端点（GLM / DeepSeek / Ollama…），页面可换模型
- 🧠 **永久记忆** —— 对话自动沉淀事实/偏好/碎片；语义召回 + 中文关键词双通道；接入 [mem0](https://github.com/mem0ai/mem0) 语义大脑（可选），不接入则用内置引擎，零额外依赖
- ✅ **待办规划** —— 对话即录入（工具调用），完成 / 延后 / 到期时间全支持
- 🖼 **碎片投递** —— 截图 Ctrl+V 粘贴、拖拽、附件；配置视觉模型后"看图→记事→建待办"；链接自动抓正文生成摘要；投递箱视图一键转待办/丢弃
- ⏰ **主动性引擎** —— 到期/逾期待办必达提醒(P0)、早安简报/晚间复盘(P1)、久违话题与意图复活回访；打扰预算分级(P0/P1/P2)+主动性等级 0-5 页面可调，主动消息全部落「Echo 提醒」会话可审计(ADR-009)
- 🌅 **今日面板** —— 默认落地页一屏回答"现在该看什么"：今天/逾期待办、反复提起的意向、未处理素材、很久以前的旧想法、连延多次的拖延点名
- 🐾 **桌宠** —— Tauri v2 桌面壳 + 双模式：内置 6 只开源像素宠物(点选切换、🐾跟随鼠标) / 照片 AI 生成专属形象(设置页内置待机·互动·走路三动作图生视频提示词)（`pip install "echo-brain[pet]"` 可选）
- 🔒 **单用户多设备** —— Bearer Token 认证；本地模式免认证
- 📦 **零运维存储** —— SQLite(WAL) + 目录文件，备份 = 拷 `data/` 目录；数据永远属于你

## 快速开始

### 方式一：uv（推荐，Windows 双击 `run.bat` 即可）

```bash
# 安装 uv(独立工具, 不碰系统 Python/conda): https://docs.astral.sh/uv/
uv sync                 # 首次自动下载 Python 3.12 并安装依赖(锁定在 uv.lock, 全 wheel 无需编译器)
uv run python main.py   # 首次运行生成 config.yaml
```

填好 `config.yaml` 里的 `llm.api_key` 再启动，打开 http://127.0.0.1:8317

### 方式二：Docker

```bash
cp config.example.yaml config.yaml   # 填入 api_key
docker compose up -d
```

### 模型配置（三选一，全走 OpenAI 兼容协议，页面里随时改）

| 服务商 | base_url | model |
|---|---|---|
| GLM | `https://open.bigmodel.cn/api/paas/v4` | `glm-4.6` / `glm-5.3-flash` |
| DeepSeek | `https://api.deepseek.com` | `deepseek-chat` |
| Ollama 本地 | `http://127.0.0.1:11434/v1` | `qwen2.5:7b` 等 |

向量检索（记忆语义召回）：推荐本地 Ollama（`qwen3-embedding` 等），或任何 OpenAI 兼容 embedding 端点；不配置则自动回退中文关键词检索（FTS5 bigram）。

## 记忆后端怎么选

| | `local`（默认） | `mem0` |
|---|---|---|
| 依赖 | 零（SQLite + numpy） | `mem0ai`（Qdrant 内嵌 + Ollama 客户端） |
| 语义抽取 | 内置中文两阶段管线（抽取+合并） | mem0 引擎 + 中文指令定制 |
| 检索 | 向量(暴力) + FTS + LIKE 三级 | mem0 向量召回 + 本地元数据重排 |
| 适合 | 极简部署、完全可控 | 想要 mem0 生态与持续演进 |

切换：`config.yaml` 里 `memory.backend: mem0`，然后跑一次迁移：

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

## 项目结构

```
src/echo/
  api/        HTTP 接口层(FastAPI: 路由/鉴权/WS/静态托管)
  services/   业务编排(对话/任务/摄取/触发器/推送)
  agent/      智能体编排(上下文组装/工具注册/AgentLoop/滚动压缩)
  memory/     记忆层(local 引擎 + mem0 后端, 工厂切换)
  llm/        模型网关(流式/视觉/embedding/重试/thinking 适配)
  db/         SQLAlchemy 模型 + 引擎 + user_version 迁移
  pet/        桌宠素材管线(可选依赖 Pillow)
web/          薄客户端(原生 ES Modules, 零构建)
desktop/      Tauri v2 桌面壳(可选)
tests/        pytest(fake 网关 + 真实 SQLite, 不触网)
docs/         架构/决策/部署文档
```

## 开发

```bash
uv sync                                   # 含 dev 依赖
uv run pytest -q                          # 73 个测试, 不触网不花钱
uv run ruff check src tests main.py scripts tools
```

CI：GitHub Actions，Python 3.10/3.11/3.12 矩阵。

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

## License

Apache-2.0
