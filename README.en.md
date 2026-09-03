# Echo — Your Personal Second Brain

<p><strong>A self-hosted AI companion that knows you better the more you talk. Permanent memory · todos & planning · proactive nudges · fragment inbox.</strong></p>

You are the emperor; Echo is your trusted steward — it never does your job, but it takes care of everything around it.

[中文](README.md) · [Architecture](docs/architecture.md) · [Decision records](docs/adr.md)

## What it does

- 💬 **Streaming chat** — any OpenAI-compatible endpoint (GLM / DeepSeek / Ollama…), swappable from the settings page
- 🧠 **Permanent memory** — facts/preferences/fragments are extracted automatically after each conversation; dual-channel recall (semantic + Chinese keyword); optional [mem0](https://github.com/mem0ai/mem0) brain (built-in zero-dependency engine otherwise)
- ✅ **Todos & planning** — created through tool calls in natural conversation; done / snooze / due dates
- 🖼 **Fragment inbox** — paste screenshots (Ctrl+V), drag & drop, attachments; with a vision model it reads images into notes and todos; links are fetched and summarized automatically
- ⏰ **Proactive triggers** — morning brief / evening review / memory reflection (sleep-time compute), pushed to clients over WebSocket with native notifications
- 🐾 **Desktop pet** — Tauri v2 shell with built-in or AI-generated companions (optional extra `pip install "echo-brain[pet]"`)
- 🔒 **Single user, many devices** — Bearer token auth; no auth needed for localhost
- 📦 **Zero-ops storage** — SQLite (WAL) + plain files; backup = copy the `data/` directory; your data stays yours

## Quick start

### Option A: uv (recommended — on Windows just double-click `run.bat`)

```bash
# Install uv first (standalone tool, touches no system Python): https://docs.astral.sh/uv/
uv sync                 # downloads Python 3.12 on first run; uv.lock pins all-wheel deps
uv run python main.py   # generates config.yaml on first run
```

Fill in `llm.api_key` in `config.yaml`, start again, open http://127.0.0.1:8317

### Option B: Docker

```bash
cp config.example.yaml config.yaml   # fill in api_key
docker compose up -d
```

### Model config (all OpenAI-compatible)

| Provider | base_url | model |
|---|---|---|
| GLM (Zhipu) | `https://open.bigmodel.cn/api/paas/v4` | `glm-4.6` / `glm-5.3-flash` |
| DeepSeek | `https://api.deepseek.com` | `deepseek-chat` |
| Ollama (local) | `http://127.0.0.1:11434/v1` | `qwen2.5:7b` etc. |

For semantic recall, a local Ollama embedding model (e.g. `qwen3-embedding`) is recommended; without one it falls back to Chinese keyword search (FTS5 bigrams).

## Choosing a memory backend

| | `local` (default) | `mem0` |
|---|---|---|
| Dependencies | none (SQLite + numpy) | `mem0ai` (embedded Qdrant + Ollama client) |
| Extraction | built-in Chinese two-phase pipeline | mem0 engine with Chinese custom instructions |
| Retrieval | vector brute-force + FTS + LIKE | mem0 recall + local metadata re-ranking |

Switch by setting `memory.backend: mem0` in `config.yaml`, then run the one-time migration (auto-backs up `data/`):

```bash
uv run python scripts/migrate_memories_to_mem0.py
```

## Project layout

```
src/echo/
  api/        HTTP layer (FastAPI: routes/auth/WS/static)
  services/   use-case orchestration (chat/tasks/ingest/triggers/push)
  agent/      agent patterns (context/tools/AgentLoop/compaction)
  memory/     memory layer (local engine + mem0 backend behind a factory)
  llm/        model gateway (stream/vision/embedding/retry/thinking adapter)
  db/         SQLAlchemy models + engine + user_version migrations
  pet/        desktop-pet asset pipeline (optional Pillow)
web/          thin client (native ES Modules, zero build)
desktop/      Tauri v2 shell (optional)
tests/        pytest (fake gateway + real SQLite, no network)
docs/         architecture / decision records
```

## Development

```bash
uv sync
uv run pytest -q
uv run ruff check src tests main.py scripts tools
```

CI: GitHub Actions, Python 3.10/3.11/3.12 matrix.

## Privacy & scope

- No multi-user SaaS — designed as a private app; all data lives in `data/`
- Nothing leaves your configured endpoints; `MEM0_TELEMETRY=FALSE` is set by default
- Not an RPA/automation executor — it remembers, reminds, and keeps you company

## License

Apache-2.0
