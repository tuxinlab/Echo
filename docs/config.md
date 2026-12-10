# 配置参考

`config.yaml`（首次运行自动生成；机密项支持环境变量覆盖 `ECHO_LLM_API_KEY` 等）。
页面「设置」标签可在线编辑并持久化回此文件（api_key 只写不回显）。

## server / storage

| 键 | 默认 | 说明 |
|---|---|---|
| `server.host` | `127.0.0.1` | 对外暴露改 `0.0.0.0`（务必配 auth.tokens） |
| `server.port` | `8317` | |
| `storage.data_dir` | `data` | 数据库/附件/向量库都在这，备份=拷目录 |

## llm（OpenAI 兼容端点）

| 键 | 说明 |
|---|---|
| `base_url` | GLM `https://open.bigmodel.cn/api/paas/v4`；DeepSeek `https://api.deepseek.com`；Ollama `http://127.0.0.1:11434/v1` |
| `api_key` | |
| `model` | 主对话模型 |
| `vision_model` | 高级覆盖: 专用视觉模型；留空=用主模型看图（主流模型原生多模态） |
| `temperature` | 0.7 |
| `max_history` | 每次对话携带的最近消息条数（20） |
| `thinking` | **新会话的默认**思考档（low/medium/high/max 等）；各家字段名与取值不同，网关自动适配；`off` 或留空 = 不发该参数（DeepSeek/Ollama）。单个对话可在输入框上方的模型按钮里临时改，只影响那个对话 |
| `utility_thinking` | 内部调用（记忆抽取/摘要/反思/待办整理）思考档。设置页「通用设置 → 高级」里，日常不用改 |
| `provider` | 当前启用的是哪一家供应商（`providers` 的键）。上面 `base_url`/`api_key`/`model` 三个运行时字段的值 = 这一家的连接；也是**新会话的默认模型** |
| `providers` | 每家供应商各存一份连接：`{id: {base_url, api_key, name, models[], model}}`。设置 →「模型」页维护（内置 18 家预设 + 自定义），点哪个模型就把那家的连接写到运行时字段；手工只填平铺三件套也能用，首次打开模型页会自动归档到对应的那家名下 |

本机端点（`127.0.0.1` / `localhost` / `::1`）不需要 api_key；其余地址都要。

## embedding（记忆向量检索）

| 键 | 说明 |
|---|---|
| `enabled` | false 时回退中文关键词检索(FTS5) |
| `base_url` | 留空复用 llm.base_url；本地 Ollama `http://host:11434/v1` |
| `api_key` | Ollama 填 `ollama` |
| `model` | 如 `qwen3-embedding:0.6b` |
| `dim` | 向量维度（mem0 后端建集合用），默认 1024 |

## memory

| 键 | 默认 | 说明 |
|---|---|---|
| `backend` | `local` | `local` 内置引擎 / `mem0` mem0 语义大脑 |
| `auto_extract` | true | 对话后后台抽取记忆 |
| `retrieval_k` | 6 | 每次注入的相关记忆条数 |
| `max_candidates` | 6 | 单次抽取的候选上限 |
| `summarize_after` | 40 | 会话消息超过此数触发滚动压缩 |

## persona

`style`（人设）、`avatar_id` / `pet_sheet_id` / `pet_meta` / `pet_mode` / `pet_builtin`（桌宠）、`dnd_start` / `dnd_end`（免打扰时段）。

## triggers（主动触发器）

```yaml
triggers:
  - name: morning_brief
    type: daily
    time: "08:30"
    style: morning_brief     # morning_brief | evening_review | memory_reflection | custom
    prompt: ""               # custom 时必填
    enabled: true
```

## push（可选转发）

`provider`: `none | ntfy | bark`，主通道始终是客户端 WebSocket 直连。

## auth

`tokens`: 留空 = 本地免认证；对外暴露必须配置长随机串。
