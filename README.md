# Echo · 个人第二大脑

私有化自托管的 AI 伙伴：越聊越懂你。自动记忆、待办规划、主动提醒、截图投递。
设计蓝图见 [DESIGN.md](DESIGN.md)。

## 功能 (V0.1)

- 💬 流式对话（OpenAI 兼容端点，GLM / DeepSeek / Ollama 随便换）
- 🧠 自动记忆：对话后后台抽取事实/偏好/碎片，参考 mem0 两阶段管线（抽取+合并），下次对话自动注入相关记忆与长期画像
- ✅ 待办：对话即录入（LLM 工具调用），支持完成 / 延后 / 到期时间
- 🖼 图片投递：配置视觉模型后，发截图即可"看图→记事→建待办"
- ⏰ 主动触发器：早安简报 / 晚间复盘（config 里启用），可推送到手机（ntfy / Bark）
- 🔒 单用户多设备：Bearer Token 认证，本地模式免认证
- 📦 零运维存储：SQLite(WAL) + 目录文件，备份 = 拷 `data/` 目录

## 快速开始

```bash
# 1. 独立虚拟环境 (不污染系统 Python; Python 3.9+)
python -m venv .venv
.venv\Scripts\activate          # Windows (bash: source .venv/Scripts/activate)
# pip 慢可换镜像: pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple

# 2. 安装依赖
pip install -r requirements.txt

# 3. 首次运行自动生成 config.yaml, 填入 llm.api_key 后再启动
python main.py

# 4. 打开 http://127.0.0.1:8317
```

模型配置示例（三选一，都走 OpenAI 兼容协议）：

| 服务商 | base_url | model |
|---|---|---|
| GLM | `https://open.bigmodel.cn/api/paas/v4` | `glm-4.6`（视觉 `glm-4v-plus`）|
| DeepSeek | `https://api.deepseek.com` | `deepseek-chat` |
| Ollama 本地 | `http://127.0.0.1:11434/v1` | `qwen2.5:7b` 等 |

API Key 也可用环境变量注入：`ECHO_LLM_API_KEY`。

## 桌面应用（Tauri v2）

桌面壳是正式客户端：托盘常驻、关窗到托盘、系统原生通知、单实例。页面与后端分离——壳内首次启动会让你填后端地址（本机或你自己的云服务器都行），模型等配置在设置页里改，数据永远在你的后端。

```bash
# 一次性工具链: Rust(rustup) + VS Build Tools(C++ 工作负载, 已装在 D 盘的机器无需再装)
# 国内网络建议给 cargo 配 rsproxy 镜像

cd desktop
npm install              # @tauri-apps/cli
npm run dev              # 开发模式
npm run build            # 产出 NSIS 安装包 desktop/src-tauri/target/release/bundle/
```

### 桌宠模式

普通窗口与桌宠模式随时切换（托盘菜单「桌宠模式」勾选，或设置页按钮）。设置页两种模式：

**模式一 · 内置宠物（默认，开箱即用）**：内置 6 只像素小伙伴（小鸡/螃蟹/小狐狸/小马/熊猫/小黄鸭），设置页点选即切换，全端同步。每只都带待机/走/跑/互动（部分还有躺卧/玩球）动作动画。素材来自开源 [tonybaloney/vscode-pets](https://github.com/tonybaloney/vscode-pets)（MIT，重打包为多行精灵表；其狗素材为 CC BY-ND 未收录，见 `web/pets/CREDITS.md`）。换素材/加宠物：`python tools/build_builtin_pets.py --src <vscode-pets media目录>`。

**模式二 · 我的专属（AI 生成，会做动作/表情）**：
1. 复制设置页给出的通用提示词
2. 拿「同一张照片 + 提示词」去豆包/即梦等图生视频平台，开「角色一致性」，生成 2-4 秒白底视频
3. 上传视频 → 点「确认使用」——后台自动抽帧、抠背景（装了 rembg 自动抠毛发，否则白底色键；视频处理需 ffmpeg）、对齐打包成精灵动画，即刻生效（另有静态照片兜底选项：上传即自动抠背景/裁剪）

桌宠交互：idle 待机循环、单击播互动动作、拖拽中播拖拽动作、双击快速记待办、待办卡常显、主动消息气泡（支持免打扰时段）、智能点击穿透、位置记忆。

**🐾 跟随鼠标**：桌宠窗口悬停形象出现操作条，点 🐾 开关「跟随」——宠物朝光标走动（近了停下回待机，远了切跑动并翻转朝向），仅桌面端可用，开关按设备记忆。

> 进阶：多动作素材可用 CLI 合并 —— `python tools/make_pet_sheet.py --action idle=idle.mp4 --action click=click.mp4 --out spritesheet.webp --meta pet.json`；全自动视频生成（需智谱视频余额）：`python tools/gen_pet_video.py --photo 宠物.png --action idle`

推送机制：后端经 WebSocket(`/ws`) 把触发器消息推给所有在线客户端（桌面端弹 Windows 原生通知 + 桌宠气泡，浏览器页签发页面通知）。ntfy/Bark 降级为可选的转发渠道，**不再是必需的推送 App**。

## 开发与测试

```bash
pip install -r requirements-dev.txt   # pytest / pytest-asyncio
pytest                                # 全量测试, 无需真实 LLM(FakeGateway 脚本化回放)
```

## 部署须知

- **单进程部署**：向量缓存与触发器调度都在进程内，不要用 `uvicorn --workers N` 多进程（状态会错乱）。个人规模单进程足够，Docker 默认即单进程。
- **附件白名单**：仅接受 图片（不含 SVG）/ txt / pdf（同源 serving 的 XSS 防线），其它类型返回 415。
- 镜像构建已通过 `.dockerignore` 排除 `.venv`/`data`/`tests` 等本地目录。

## Docker 部署（云服务器）

```bash
cp config.example.yaml config.yaml   # 编辑后
docker compose up -d
```

对外暴露时务必：`server.host` 保持容器内 `0.0.0.0`（compose 已带），并在 `auth.tokens` 里加一个长随机串，Web 设置页填入令牌。

## 使用提示

- 聊天里说"帮我记一下周五要交报告" → 自动建待办，右侧面板可见
- 发截图 + "这个后面试试" → 视觉模型理解后存为情景记忆并可建待办
- 待办手动输入支持 `标题 @2025-09-10` 快速带时间
- 记忆页可搜索/删除（"忘掉"），向量未配置时自动回退关键词检索
- 触发器示例（config.yaml）：

```yaml
triggers:
  - name: morning_brief
    type: daily
    time: "08:30"
    style: morning_brief
    enabled: true

push:
  provider: ntfy            # 或 bark
  ntfy_url: https://ntfy.sh
  ntfy_topic: 我的私有topic
```

## 目录

```
echo/    后端(FastAPI): config db llm memory chat scheduler push api
web/     薄客户端(无构建, 可整体替换)
data/    运行时生成: echo.db(WAL) + files/ + triggers_state.json
```

## 路线图

见 [DESIGN.md §10](DESIGN.md)。下一步：V0.2 待办视图与每日计划、V0.3 主动推送完善、V0.5 Tauri 桌面端、V1.0 Live2D 虚拟形象（情绪标签协议已就绪）。
