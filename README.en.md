# Echo — Your Personal Second Brain

<p><strong>A self-hosted AI companion that knows you better the more you talk. Permanent memory · todos & planning · proactive nudges · fragment inbox.</strong></p>

You are the emperor; Echo is your trusted steward — it never does your job, but it takes care of everything around it.

[中文](README.md) · [Architecture](docs/architecture.md) · [Decision records](docs/adr.md)

## What it does

- 💬 **Streaming chat** — any OpenAI-compatible endpoint (GLM / DeepSeek / Ollama…); the Models page keeps one profile per provider, switchable with a click
- 🧠 **Permanent memory** — facts/preferences/fragments are extracted automatically after each conversation; dual-channel recall (semantic + Chinese keyword); bi-temporal and auditable ("used to like it, not anymore" supersedes instead of overwrites — memories can be confirmed/doubted/corrected/jumped back to the source conversation; low-trust memories are flagged as unconfirmed); optional [mem0](https://github.com/mem0ai/mem0) brain (built-in zero-dependency engine otherwise)
- 💭 **Intention lifecycle** — "things you once wanted to do" get their own habitat: often-mentioned intentions are tracked, put-down twice means no more nagging (revivable from the audit page)
- 📅 **Events / time facts** — birthdays, meetings, deadlines tracked separately from todos; weekly/monthly/yearly recurrence auto-rolls forward; same-day P0 reminder
- 🏠 **Home (default landing page)** — a greeting + universal capture box (type / paste a link / drop a screenshot, all from here) answering "what should I look at now": today's three things that matter, the next-7-days schedule, what Echo remembers for you (profile / attention flow / stalled ideas), and unprocessed fragments; a Companion lives in the corner — hover to hear it, click to enter the workspace
- 🌅 **Workspace** — session sidebar + Today / Reminders / Todos / Inbox / Memories tabs; the Today panel answers it in six sections: due/overdue todos, upcoming events, recent thoughts, unprocessed fragments, long-forgotten ideas, chronically-snoozed callouts
- 📱 **Mobile capture** — installable PWA; share text/links straight into Echo from your phone (Android share target / iOS Shortcuts)
- ✅ **Todos & planning** — created through tool calls in natural conversation; done / snooze / due dates
- 🖼 **Fragment inbox** — paste screenshots (Ctrl+V), drag & drop, attachments; with a vision model it reads images into notes and todos; links are fetched and summarized automatically
- ⏰ **Proactive triggers** — morning brief / evening review / memory reflection (sleep-time compute), pushed to clients over WebSocket with native notifications; reminders are visible: each one pops an in-app banner (top-right, auto-dismiss in 10s, click to jump) and lands in the workspace **Reminders** tab with an unread dot; optional ntfy / Bark push to your phone; browser Web Push as the offline fallback (optional extra `pip install "echo-brain[webpush]"`)
- 🐾 **Desktop pet (three modes)** — **Parametric cat** (default): a cat is a JSON spec rendered live on canvas — **zero asset files**; all 7 motions are code-driven (idle breathing/blinking, walk/run/wander, click wave, drag, typing-along while the AI works); 5 presets (black / orange tabby / Siamese / calico / tuxedo) and **AI can sculpt it** — just say "make it orange with heterochromia" in chat, or via MCP from an external AI. Also **built-in sprites** (6 open-source pixel pets, 🐾 follow-cursor) and **my own** (photo + image-to-video, with built-in five-part prompts). (optional extra `pip install "echo-brain[pet]"`)
- 👀 **Situational awareness** — the pet covers its eyes 🙈 while you type a password (Win32 + UIA detection, browser password fields included); reminder banners go silent during fullscreen games/video (messages still land in the inbox); while Echo thinks or calls tools the pet shows "thinking…" and types along
- 🖥 **Desktop shell** (Tauri v2) — transparent always-on-top pet window, smart click-through (only the pet/cards are interactive), close-to-tray, single instance, global Alt+P shortcut, follow-cursor, wandering; **launch at login** and **auto-update** (GitHub Releases manifest + streaming SHA-256 + silent NSIS install)
- 🔌 **MCP endpoint** — enable `config.mcp.enabled` and any MCP client (Claude Desktop / other AI frontends) can reuse Echo over `/api/mcp`: remember, recall, list/create todos, and **sculpt the desktop pet** — all against the same second brain
- 🔒 **Single user, many devices** — Bearer token auth; no auth needed for localhost
- 📦 **Zero-ops storage** — SQLite (WAL) + plain files; backup = copy the `data/` directory; your data stays yours

## Quick start

### Option A: uv (recommended — on Windows just double-click `run.bat`)

```bash
# Install uv first (standalone tool, touches no system Python): https://docs.astral.sh/uv/
uv sync                 # downloads Python 3.12 on first run; uv.lock pins all-wheel deps
uv run python main.py   # generates config.yaml on first run
```

Fill in `llm.api_key` in `config.yaml`, start again, open http://127.0.0.1:8317 (or just start and fill the key in Settings → Models)

### Option B: Docker

```bash
cp config.example.yaml config.yaml   # fill in api_key
docker compose up -d
```

### Model config (Settings → Models: pick a preset, paste a key, switch anytime)

The Models page ships a provider preset catalog grouped by region (CN / international / local); each provider keeps its own profile (base_url + key + model), all storable at once:

| Group | Presets |
|---|---|
| CN | Zhipu GLM · Z.ai · DeepSeek · Alibaba Bailian (Qwen) · Kimi |
| International | OpenAI · Anthropic Claude · xAI Grok · Google Gemini · OpenRouter |
| Local | Ollama · LM Studio (local endpoints need no key) |

Any OpenAI-compatible endpoint outside the catalog goes under "Custom"; "fetch from provider" pulls the live model list (the catalog is just common defaults, so new models don't wait for a README update).

For semantic recall, a local Ollama embedding model (e.g. `qwen3-embedding`) is recommended; without one it falls back to Chinese keyword search (FTS5 bigrams).

## Desktop pet in three modes

Settings → Desktop pet. Pick one, switch anytime; the three modes are independent.

| Mode | What it is | Best for |
|---|---|---|
| **Parametric cat** (default) | A cat is a JSON spec (coat / pattern / heterochromia / pupils / tail / chubbiness / spots) rendered live on canvas. 5 presets, one click each. **AI can sculpt it** — say "orange tabby, rounder, heterochromia" in chat and it hot-swaps; external AIs can do it over MCP too | Swapping cats instantly without preparing assets |
| **Built-in sprites** | 6 open-source pixel pets (chick / crab / fox / horse / panda / duck) | Pixel-art look, works out of the box |
| **My own** | Upload pet photos + image-to-video clips; the backend extracts frames, removes backgrounds, aligns across actions and packs a sprite sheet | Putting your real pet on the desktop |

**The parametric cat's 7 motions**: idle (breathing/blinking), walk, run, wander, click wave, drag, typing-along — all code-driven, so every sculpted cat gets all of them for free.

**Desktop interactions**

| Action | Effect |
|---|---|
| Single click | Play the interaction motion |
| Double click | Quick-add a todo (`task @2026-09-10` supported) |
| Drag | Move it; position is remembered |
| Right click | Context menu (close pet) |
| Hover | Action bar (open main window / follow cursor) |
| **Alt+P** | Toggle follow-cursor globally |

**Tray menu**: show main window / show pet / close pet / **launch at login** / **check for updates** / quit.

**Situational awareness** (automatic): the pet covers its eyes while you type a password; reminder banners go silent in fullscreen games/video; while Echo works the pet shows "thinking…" and types along.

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
  services/   use-case orchestration (chat/tasks/events/ingest/triggers/planner/push/webpush)
  agent/      agent patterns (context/tools/AgentLoop/compaction)
  memory/     memory layer (local engine + mem0 backend behind a factory)
  llm/        model gateway (stream/vision/embedding/retry/thinking adapter)
  db/         SQLAlchemy models + engine + user_version migrations
  pet/        desktop pet: parametric-cat schema (design) + prompts + asset pipeline (sheet/avatar, optional Pillow)
web/          thin client (native ES Modules, zero build); param-pet.js is the canvas renderer
desktop/      Tauri v2 shell (Rust modules: tray/sidecar/hit_test/privacy/fullscreen/autostart/updater)
tests/        pytest (fake gateway + real SQLite, no network)
docs/         architecture / decision records
```

## Development

```bash
uv sync
uv run pytest -q                          # 375 tests, no network, no API spend
uv run ruff check src tests main.py scripts tools
node tools/e2e_models.mjs                 # headless-Chrome E2E (isolated instance, touches no real config)
```

Desktop shell:

```bash
cd desktop
npm install
npm run tauri:dev      # dev with hot reload
npm run tauri:build    # produce the NSIS installer
cd src-tauri && cargo test && cargo clippy
```

CI: GitHub Actions, Python 3.10/3.11/3.12 matrix; `desktop.yml` builds and publishes the installer on `v*` tags.

## Privacy & scope

- No multi-user SaaS — designed as a private app; all data lives in `data/`
- Nothing leaves your configured endpoints; `MEM0_TELEMETRY=FALSE` is set by default
- Not an RPA/automation executor — it remembers, reminds, and keeps you company

## License

Apache-2.0
