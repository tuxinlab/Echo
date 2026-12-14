# 部署指南

## 档位总览

| 档位 | 后端位置 | 数据位置 | 适合 |
|---|---|---|---|
| 全本地 | 本机 | 本地 `data/` | 隐私优先 |
| 混合 | 云服务器 | NAS / 对象存储挂载 | 手机随时可达 |
| 全云 | 云服务器 | 云盘 | 省心 |

## 本机（最常见）

```bash
uv sync
uv run python main.py               # 127.0.0.1:8317
```

Windows：双击 `run.bat`（自动装 uv、同步依赖、启动）。

对外暴露（局域网/公网）：

```yaml
server:
  host: 0.0.0.0
auth:
  tokens: ["一个长随机串"]           # 必须！
```

免 token 只对同源页面与桌面壳放行（跨站请求返回 403/WS 4403）：手机、电脑、云端页面
访问另一个地址的后端时，必须配 `auth.tokens`，否则会被这道同源守卫挡住。

## Docker

```bash
cp config.example.yaml config.yaml   # 填 api_key
docker compose up -d                 # 端口 8317, 数据卷 ./data
```

镜像来自 `ghcr.io/tuxinlab/echo`（跟随 Release 发布；tag 有 `vX.Y.Z` / `vX.Y` / `latest`），
compose 默认拉预构建镜像；想从源码构建，注释 `image:`、放开 `build: .`。

容器默认 UTC，而 Echo 的到期/今日判断用的是 naive 本地时间——**必须把时区设成你所在的时区**，
否则"今天该做什么"会在你的早晨整段错位、提醒也会提前或推后数小时：

```yaml
services:
  echo:
    environment:
      TZ: Asia/Shanghai          # 与你的浏览器/手机同一时区
```

镜像：官方 uv 基础镜像，`uv sync --frozen` 按 uv.lock 安装（全 wheel，镜像内无需编译器）。

> 上面的 `./config.yaml:/app/config.yaml:ro` 是只读挂载：设置页保存会失败（接口返回 `persisted: false`，改动仅在本次运行内生效）。
> 需要在页面上改配置就把 `:ro` 去掉；只想改配置就停服改文件再启动。
> 用 `ECHO_LLM_API_KEY` 注入密钥时，该值只留在进程内，不会被写回 config.yaml。

## 数据与备份

一切都在 `data/` 目录：

```
data/echo.db(+wal/shm)   SQLite 元数据 + FTS 索引
data/files/              附件(内容寻址)
data/qdrant/             mem0 向量库(仅 mem0 后端)
data/mem0_history.db     mem0 历史(仅 mem0 后端)
data/triggers_state.json 触发器当日状态
```

备份 = 停服后拷目录（或用 [Litestream](https://litestream.io/) 在线复制 SQLite）。

## 反向代理（HTTPS）

```nginx
location / {
    proxy_pass http://127.0.0.1:8317;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;      # WebSocket
    proxy_set_header Connection "upgrade";
    proxy_buffering off;                          # SSE 流式必须关缓冲
}
```

## 本地 Ollama embedding（推荐）

记忆语义召回不依赖云端：

```yaml
embedding:
  enabled: true
  base_url: http://<ollama主机>:11434/v1
  api_key: ollama
  model: qwen3-embedding:0.6b
  dim: 1024
```

## 切换记忆后端 → mem0

```bash
uv run python scripts/migrate_memories_to_mem0.py   # 自动备份 data/
```

见 [ADR-008](adr.md)。

## 对外开放 MCP（让 Claude Code / 其它 AI 复用这份第二大脑）

Echo 把记忆、待办、日程、桌宠等能力暴露为 MCP 工具（`mcp.enabled` 开启后挂 `/api/mcp`）。让 Claude Code 接入：

```bash
# 1. 设置页开「对外开放 (MCP)」, 并确认 auth.tokens 已配置
# 2. 注册进 Claude Code(user 级, 令牌走请求头):
claude mcp add --transport http -s user echo "http://127.0.0.1:8317/api/mcp" \
  --header "Authorization: Bearer <你的令牌>"
claude mcp list   # 应显示 echo: ✔ Connected
```

### 重要: 同时加一条使用指引, 否则加了也不常用

MCP 工具的描述会进入 Claude Code 的模型上下文, 但**竞争不过宿主自己的系统提示**——
实测中「你了解我吗/我的习惯」这类问题, Claude Code 只背本地笔记(MEMORY.md), 从不主动查 Echo;
「提醒我 X 点做…」也常被会话内的定时任务抢走(关掉对话就失效), 而 Echo 的到期提醒跨设备必达。
把下面这段加进**同一份** Claude Code 的 `~/.claude/CLAUDE.md`(或项目 CLAUDE.md), 模型才会主动用:

```markdown
# Echo 第二大脑（MCP）使用指引
回答关于用户本人的问题（习惯/偏好/背景/作息/兴趣）时，先用 echo MCP 的 `echo_profiles`（画像）或 `echo_recall`（按话题检索）查证——Echo 跨设备长期沉淀的个人记忆，比本地对话笔记更完整；本地 memory 只记录项目协作笔记。用户明确说"记住…"的个人事实也优先写 Echo（echo_remember）。周期性日程（例会/生日/到点要做的事）用 echo_add_event（带到点提醒），不要记成记忆。
```

### 开发态与正式版的地址差异

- **源码运行**(`python main.py`): 地址固定 `http://127.0.0.1:8317/api/mcp`, 令牌在 config.yaml 的 `auth.tokens`。
- **安装版桌面壳**: 内置后端端口会因占用漂移(8317→8318)且令牌由壳自动生成——到 设置 →「连接与安全」→ 对外开放 (MCP) 点「复制接入地址(含令牌)」拿**当期**地址; 端口漂移后需重新注册。固定地址/自动更新接入属后续增强。

其它 MCP 客户端(Claude Desktop 等)同理: 地址加 `?token=<令牌>` 或请求头 `Authorization: Bearer <令牌>`。


## 升级

```bash
git pull
uv sync
uv run python main.py    # schema 迁移自动执行(PRAGMA user_version)
```
