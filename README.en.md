# Echo — Your Personal Second Brain

<p align="center"><img src="web/assets/icon-512.png" width="120" alt="Echo"></p>

<p><strong>A self-hosted AI companion that knows you better the more you talk. Permanent memory · todos & planning · proactive nudges · fragment inbox.</strong></p>

<p align="center">
  <a href="https://github.com/tuxinlab/Echo/actions/workflows/ci.yml"><img src="https://github.com/tuxinlab/Echo/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License: Apache-2.0"></a>
  <a href="https://github.com/tuxinlab/Echo/releases"><img src="https://img.shields.io/github/v/release/tuxinlab/Echo" alt="Release"></a>
</p>

A fun analogy: you are the emperor; Echo is your trusted steward — it never does your job, but it takes care of everything around it.

**Why "Echo"?** As a kid you'd shout into a valley and seconds later your own words came back. Echo is that valley for your memory: the topic untouched for months, the idea you set aside, the deadline around the corner — whatever you've said returns softly, at the right moment.

[中文](README.md)

## What it does

- 💬 **Streaming chat** — any OpenAI-compatible endpoint (GLM / DeepSeek / Ollama…); the Models page keeps one profile per provider, switchable with a click
- 🧠 **Permanent memory** — facts/preferences/fragments are extracted automatically after each conversation; dual-channel recall (semantic + Chinese keyword); bi-temporal and auditable ("used to like it, not anymore" supersedes instead of overwrites — memories can be confirmed/doubted/corrected/jumped back to the source conversation; low-trust memories are flagged as unconfirmed); optional [mem0](https://github.com/mem0ai/mem0) brain (built-in zero-dependency engine otherwise)
- 💭 **Intention lifecycle** — "things you once wanted to do" get their own habitat: often-mentioned intentions are tracked, put-down twice means no more nagging (revivable from the audit page)
- 📅 **Events / time facts** — birthdays, meetings, deadlines tracked separately from todos; weekly/monthly/yearly recurrence auto-rolls forward; same-day P0 reminder
- 🏠 **Home (default landing page)** — a greeting + universal capture box (type / paste a link / drop a screenshot, all from here) answering "what should I look at now": today's three things that matter, the next-7-days schedule, what Echo remembers for you (profile / attention flow / stalled ideas), and unprocessed fragments; a Companion lives in the corner — hover to hear it, click to enter the workspace
- 🌅 **Chat** — session sidebar + Today / Reminders / Todos / Inbox / Memories tabs; the Today panel answers it in six sections: due/overdue todos, upcoming events, recent thoughts, unprocessed fragments, long-forgotten ideas, chronically-snoozed callouts
- 📱 **Mobile capture** — installable PWA; share text/links straight into Echo from your phone (Android share target / iOS Shortcuts)
- ✅ **Todos & planning** — created through tool calls in natural conversation; done / snooze / due dates
- 🖼 **Fragment inbox** — paste screenshots (Ctrl+V), drag & drop, attachments; with a vision model it reads images into notes and todos; links are fetched and summarized automatically
- ⏰ **Proactive triggers** — morning brief / evening review / memory reflection (sleep-time compute), pushed to clients over WebSocket with native notifications; reminders are visible: each one pops an in-app banner (top-right, auto-dismiss in 10s, click to jump) and lands in the workspace **Reminders** tab with an unread dot; optional ntfy / Bark push to your phone; browser Web Push as the offline fallback (optional extra: `uv sync --extra webpush` from source)
- 🐾 **Desktop pet (three modes)** — **Parametric cat** (default): a cat is a JSON spec rendered live on canvas — **zero asset files**; all 7 motions are code-driven (idle breathing/blinking, walk/run/wander, click wave, drag, typing-along while the AI works); 5 presets (black / orange tabby / Siamese / calico / tuxedo) and **AI can sculpt it** — just say "make it orange with heterochromia" in chat, or via MCP from an external AI. Also **built-in sprites** (6 open-source pixel pets, 🐾 follow-cursor) and **my own** (photo + image-to-video, with built-in five-part prompts). (optional extra: `uv sync --extra pet` — Pillow is only needed for the asset pipeline)
- 👀 **Situational awareness** — the pet covers its eyes 🙈 while you type a password (Win32 + UIA detection, browser password fields included); reminder banners go silent during fullscreen games/video (messages still land in the inbox); while Echo thinks or calls tools the pet shows "thinking…" and types along
- 🖥 **Desktop shell** (Tauri v2) — transparent always-on-top pet window, smart click-through (only the pet/cards are interactive), close-to-tray, single instance, global Alt+P shortcut, follow-cursor, wandering; **launch at login** and **auto-update** (GitHub Releases manifest + streaming SHA-256 + silent NSIS install)
- 🔌 **MCP endpoint** — flip the switch in Settings → Status → "External access (MCP)" (applies instantly, written back to `config.yaml`; or edit `config.mcp.enabled` by hand) and any MCP client (Claude Desktop / other AI frontends) can reuse Echo over `/api/mcp` via 15 tools: remember, recall & forget memories; **browse the memory library and drive memory lifecycle** (confirm / doubt / shelve / revive / edit); browse the user profile and recent focus trends; list/create/update todos; manage events; and **sculpt the desktop pet or draft prompts for a custom one** — all against the same second brain For the full setup recipe (including a Claude Code usage rule), see [docs/deploy.md](docs/deploy.md).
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
cp config.example.yaml config.yaml   # fill in api_key (and auth.tokens for remote use)
docker compose up -d
```

`docker compose up -d` pulls the official pre-built image `ghcr.io/tuxinlab/echo` (published with each Release, tagged `v1.2.0` / `v1.2` / `latest`); to build from source, comment out `image:` in the compose file and enable `build: .` instead.

### Security model (self-hosting notes)

- **Default**: listens on `127.0.0.1` only, no token — same-machine browsers/desktop shell just work; other devices on your LAN cannot read or write cross-site (strict same-origin check).
- **Docker guardrail**: the container listens on `0.0.0.0` inside the Docker network and **refuses to start** if `auth.tokens` is empty — a copied compose file can never silently expose your second brain. The host port stays bound to `127.0.0.1`.
- **Remote/public**: set a long random token in `auth.tokens`, enter the same token in each client, and put TLS in front (reverse proxy). Prefer the `Authorization` header; `?token=` query strings end up in proxy logs.
- **Link fetching**: pasted URLs are fetched from public sites only; private/internal addresses are refused by default (`ingest.allow_private` to override, at your own risk).

### Model config (Settings → Models: pick a preset, paste a key, switch anytime)

The Models page ships a provider preset catalog grouped by region (CN / international / local); each provider keeps its own profile (base_url + key + model), all storable at once:

| Group | Presets |
|---|---|
| CN | Zhipu GLM · Z.ai · DeepSeek · Alibaba Bailian (Qwen) · Kimi |
| International | OpenAI · Anthropic Claude · xAI Grok · Google Gemini · OpenRouter |
| Local | Ollama · LM Studio (local endpoints need no key) |

Any OpenAI-compatible endpoint outside the catalog goes under "Custom"; "fetch from provider" pulls the live model list (the catalog is just common defaults, so new models don't wait for a README update).

For semantic recall, a local Ollama embedding model (e.g. `qwen3-embedding`) is recommended; without one it falls back to Chinese keyword search (FTS5 bigrams). Enable one later and current, non-blank memories get embedded in the background on the next start (batched, progress in the logs; resumes on a later start if the endpoint is down) — no script needed.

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

**Installer**: if you don't want to wait for a tag, run from source via [Development](#development); official releases cut a Windows NSIS installer (shell + bundled backend sidecar) on every `v*` tag, published on GitHub Releases (https://github.com/tuxinlab/Echo/releases). For networks in mainland China, download from the mirror: https://tuxinlab.cn/echo-update/ (the in-app updater uses GitHub Releases first and falls back to this mirror when GitHub is unreachable or its download CDN times out).

**Situational awareness** (automatic): the pet covers its eyes while you type a password; reminder banners go silent in fullscreen games/video; while Echo works the pet shows "thinking…" and types along.

## Mobile capture (see something good, toss it to Echo)

**Android / desktop Chrome (PWA share target)**: open the Echo home page in your browser → menu "Install app / Add to home screen"; from then on, "Share → Echo" in any app sends text and links straight into the **Echo Reminders** session (links are fetched and summarized automatically, and Echo turns them into todos on the fly). The first share asks for the backend address and token once, same as the web app. Note: installing the PWA requires HTTPS (or localhost).

**iOS (Shortcuts recipe, zero server-side changes)**:
1. Shortcuts app → new shortcut → enable "Share Sheet" (receive shares);
2. Add a "Text" action to assemble what you're sending, or use the shared input directly;
3. Add "Get Contents of URL" → method `POST`, URL `https://your-backend/api/attachments`, header `Authorization: Bearer <your token>`, request body type "File" (this is the route for screenshot shares);
4. For plain text/links, use `POST /api/chat` with a JSON body `{"content": "..."}` instead (same header);
5. Name it "Save to Echo" and it appears in the share menu.

## Architecture in one minute

| Layer | Choice |
|---|---|
| Backend | Python 3.10–3.12 · FastAPI + Uvicorn (single async process; `python main.py` is everything) |
| Storage | SQLite (WAL) + FTS5 (bigram Chinese tokenization) · SQLAlchemy 2.0 async · `user_version` migrations |
| Memory | built-in local engine (numpy vectors + FTS + LIKE) ⇄ mem0, switched in one config place |
| Model gateway | any OpenAI-compatible endpoint: streaming / tools / vision / embeddings; thinking-tier models get graded `thinking` injection with automatic fallback |
| Frontend | native ES Modules, zero build; SSE chat stream + WebSocket push; installable PWA; the parametric pet is a canvas-2D renderer |
| Desktop | Tauri v2 (Rust shell: transparent pet window / click-through / password privacy / fullscreen mute / autostart / auto-update / NSIS installer) |
| Tooling | uv-pinned deps · pytest + ruff · GitHub Actions |

Layers depend strictly downward: `api → services → agent → memory/llm → db`. One chat request:

```
POST /api/chat (SSE)
 └─ history window → URLs fetched & summarized into episodic memory
    → system prompt: persona + time + rolling summary + long-term profile
      + recalled memories (credibility-weighted) + todo/event digest
    → AgentLoop: model streams → tool calls (memory/todos/events/pet…) → up to 4 rounds
    → agent_status phase broadcast (pet "thinking/working" act)
    → assistant persisted (partial text on interrupt)
    → background: two-phase memory extraction + rolling session compaction
```

Wire protocols: SSE chat events `session / delta / tool / emotion / status / done / error` (pinned by a contract test); WS push `hello / trigger / task_due / change / config / agent_status` + ping-pong heartbeat.

### Seven data models

Raw (original messages) · Semantic (facts/preferences, bi-temporal + credibility) · Episodic (situational fragments) · Intention (with a lifecycle) · Task (todos, done/snooze semantics) · Event (time facts, only "next time") · Inbox (unprocessed fragments to handle)

### Storage

Everything lives under `data/` — backup = copy the directory: `echo.db` (metadata + FTS), `files/` (attachments, content-addressed by sha256), `qdrant/` (mem0 vector store in local mode, no server process), `triggers_state.json` (interruption-budget ledger), `webpush_subscriptions.json` (Web Push subscriptions), `plan.json` (AI daily plan). Details in [docs/architecture.md](docs/architecture.md).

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

The backend is built at startup — restart the process for the switch to take effect (changing it in the settings page does not hot-apply).

Changed your mind? Switch back to `local`; the local SQLite catalog is always kept — every write goes to both sides.

## Deployment tiers (trust levels, one config decides)

| Tier | Backend runs on | Data lives in | Best for |
|---|---|---|---|
| All-local | your machine | local `data/` | privacy first; pair with cloud-drive/Litestream backups |
| Hybrid | a cloud server | pointed at NAS/object storage | phone reachable anywhere |
| All-cloud | a cloud server | cloud drive | zero fuss |

Clients only fill in "backend address + token": the browser works out of the box; the Tauri desktop shell lives in [desktop/](desktop/); phone browsers/PWA connect the same way.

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
scripts/      one-off scripts (mem0 migration / memory re-embedding / VAPID key generation)
tools/        pet asset pipeline (video → sprite sheet, needs ffmpeg) · E2E script (e2e_models.mjs) · icon generation
tests/        pytest (fake gateway + real SQLite, no network)
docs/         architecture / decision records
```

## Development

```bash
uv sync
uv run pytest -q                          # 510 tests, no network, no API spend
uv run ruff check src tests main.py scripts tools
node tools/e2e_models.mjs                 # headless-Chrome E2E (isolated instance, touches no real config)
```

Desktop shell:

```bash
cd desktop
npm install
npm run dev            # dev with hot reload
npm run build          # produce the NSIS installer
cd src-tauri && cargo test && cargo clippy
```

CI: GitHub Actions, Python 3.10/3.11/3.12 matrix; `desktop.yml` builds and publishes the Windows NSIS installer (shell + bundled backend sidecar) on `v*` tags — see GitHub Releases.

## Troubleshooting (Windows)

| Symptom | Cause and fix |
|---|---|
| `running scripts is disabled` | PowerShell execution policy blocks the Activate script → just use `uv run`, no activation needed |
| `Microsoft Visual C++ 14.0 is required` | some dependency fell back to a source build → this project's uv.lock is all-wheel; seeing this means the lockfile wasn't followed |
| Garbled Chinese / UnicodeEncodeError in the console | GBK console → the entry point already switches to UTF-8; if it persists, use `chcp 65001` |
| Slow pip/uv downloads | configure a mirror: `[[index]]` per the uv docs, or pip's `global.index-url` |
| Port already in use | `python main.py --port 8318` — change it freely |

## Contributing

- Dev setup, layering rules and commit conventions: [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md). Skim [docs/architecture.md](docs/architecture.md) and the decisions in [docs/adr.md](docs/adr.md) before your first PR.
- **Please report security issues privately** per [docs/SECURITY.md](docs/SECURITY.md) — no public issues.
- Code comments and docs are predominantly Chinese; issues are welcome in either language.

## Privacy & scope

- No multi-user SaaS — designed as a private app; all data lives in `data/`
- Nothing leaves your configured endpoints; `MEM0_TELEMETRY=FALSE` is set by default
- Not an RPA/automation executor — it remembers, reminds, and keeps you company

## License

[Apache-2.0](LICENSE)
