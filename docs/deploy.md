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

## 升级

```bash
git pull
uv sync
uv run python main.py    # schema 迁移自动执行(PRAGMA user_version)
```
