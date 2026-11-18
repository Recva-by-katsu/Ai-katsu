# Changelog

All notable changes to KATSU AI Autopilot. Format based on Keep a Changelog;
versions follow Semantic Versioning.

## [1.3.0] — 2026-11-16

Documentation as an interface. The API now describes itself well enough for a
human with a browser *and* for an AI assistant with no key in the chat.

### Added

- **Authorize button on `/docs`.** `custom_openapi()` declares
  `components.securitySchemes.HTTPBearer` (`type: http`, `scheme: bearer`,
  `bearerFormat: "JWT or sk-katsu API key"`) and per-operation `security` on every
  protected path. FastAPI only renders *Authorize* when a scheme exists; auth here
  is parsed from the raw `Authorization` header, so the default schema had none —
  that was the real reason there was nowhere to paste a key. `/docs` also explains
  the flow in its description.
- **`GET /llms.txt`** — plain-text guide for agents (`text/plain`, `no-store`):
  auth, core flow, status machine, error and limit tables, secret-handling rules.
  The endpoint list is generated from the live OpenAPI schema, so it cannot drift.
- **`GET /v1/meta`** — public JSON: `name`, `version`, `api_prefix`, `auth`,
  `capabilities[]`, `docs{}`, `limits{}`, `endpoints[]` (with `auth: true/false`)
  and `base_url` taken from `x-forwarded-host`/`x-forwarded-proto`.
- **`docs/AGENT_API.md`** — long-form agent guide: exact commands *and* full
  response bodies (chat, streaming, vision, builds, sandbox, errors, limits),
  the `kind` enum (`auto|website|video|script`), the build status machine
  including the human-only `waiting_approval` step.
- **`scripts/katsu_client.py`** — stdlib-only reference client and CLI
  (`meta|models|chat|build`); works without a key for public endpoints.
- **`integrations/telegram/bot_ai.py`** — deployable long-polling bot
  (`/start`, `/help`, `/chat`, `/build`, `/builds`, `/status`, `--check`) that keeps
  the API key on the host and uploads the finished ZIP as a document.
- Landing page and `README.md`/`API.md` link the new entry points; `/llms.txt` is
  in the repository root as well.

### Changed

- OpenAPI tag groups and a longer API description (auth, streaming, builds,
  error format) so the Swagger page is readable on its own.

### Tests

- `backend/tests/test_agent_api.py` (13): bearer scheme + per-operation
  `security`, public paths stay unauthenticated, `/docs` served, `/llms.txt`
  content and host handling, `/v1/meta` shape and doc links, reference-client
  request building / public-without-key / `waiting_approval`, Telegram multipart
  and chat payload. Suite: **109 passed, 7 skipped**.

## [1.2.1] — 2026-11-17

Audit pass over 1.1.0/1.2.0. No feature changes; correctness, cleanup and docs.

### Fixed

- **Builds no longer leave workspaces behind.** The sandbox workspace is deleted
  as soon as the ZIP is stored on the data volume (previously it stayed until the
  build was deleted, so the sandbox volume grew with every build).
- **`can_create` returns an HTTP status** instead of the router guessing it from
  the message text ("Kuota" → 429); disabled builder/sandbox is now always 503.
- **Scheduling without an event loop** (e.g. a future sync caller) closes the
  coroutine and marks the build `failed` instead of leaking a coroutine and
  leaving the build at `queued` forever.
- **Deleting a build while it runs** no longer crashes the background task with
  a SQLAlchemy refresh error.
- **AI builder page** read `sandbox_auto_approve` while the API returns
  `auto_approve`, so the "auto-install aman / approval manual" badge was always
  the same; the polling loop also no longer performs side effects inside a state
  updater.
- **Docs drift:** dashboard page count (19, was 17), test counts
  (103 collected: 96 default + 7 end-to-end), Telegram `/build` documented in
  `integrations/telegram/README.md`, `.env.example` documents `SANDBOX_ALLOW_HOSTS`.
- **`status.sh`** prints a *Builder sandbox* health line; CI no longer sets an
  unused `KATSU_ENABLE_BOOTSTRAP` variable; dead code removed
  (`ApprovalIn`, `Verdict.appends`, `sandbox.write_file`), unused test import.

## [1.2.0] — 2026-11-17

### Added

- **The bot now builds, not just answers.** `POST /v1/builds` takes a plain
  request ("buatkan website company profile 3 halaman", "bikin video slideshow
  10 detik") and the agent plans it, writes the files, installs what it needs and
  returns a finished **ZIP**: `GET /v1/builds/{id}/download`. Works from the
  dashboard (**AI builder** page) and from Telegram with `/build <permintaan>` —
  the bot sends the ZIP as a document in the same chat.
- **Auto-run policy for installs** (`SANDBOX_AUTO_APPROVE=true`): commands that
  touch only the workspace run immediately; `pip`/`npm`/`git clone` from
  allow-listed hosts (PyPI, npm, GitHub) are vetted and installed **without**
  asking; unknown hosts and `curl … | sh` **pause the build** until an admin
  approves it (`POST /v1/builds/{id}/approve`); `docker`/`mount`/`ssh`/`sudo`
  and friends are blocked and fail the build with a reason.
- **Planner with a safety net.** The local model writes the plan as JSON; if no
  model is pulled (or it answers garbage) the builder falls back to built-in
  templates for website / video / script, so the feature works on a fresh VPS.
- **Video via ffmpeg.** The `video` kind renders title cards with `drawtext`
  (DejaVu fonts are now in the image), concatenates them and produces
  `katsu-video.mp4` — real files, not a promise.
- Quotas and limits: `BUILD_DAILY_LIMIT` (5 builds/24 h per user),
  `BUILD_MAX_STEPS` (12 commands), `BUILD_STEP_TIMEOUT` (300 s),
  `BUILD_MAX_ZIP_MB` (50), plus the existing sandbox isolation. Builds
  interrupted by a restart are marked failed instead of hanging forever.
- Audit trail: `build.create`, `build.exec`, `build.exec.blocked`,
  `build.approve`, `build.download`, `build.cancel`, `build.delete`.
- CI: new `AI builder end-to-end (real sandbox)` job runs the agent against the
  built sandbox image — website build, real package install from PyPI, ffmpeg
  video render, unknown-host pause, blocked escape.

### Notes / limits

- Video is **composed** with ffmpeg (text cards, images, audio you provide).
  Generative text-to-video is not possible on 4 vCPU without a GPU.
- A build is serialised: one at a time per instance (`BUILD` semaphore) so chat
  keeps responding while a project is being built.
- The planner depends on the local model's quality; the templates are the floor,
  not the ceiling. Complex apps may need several prompts.
- ZIPs are stored on the `katsu_data` volume; deleting a build removes both the
  ZIP and the sandbox workspace.

## [1.1.0] — 2026-11-16

### Added

- **Sandbox: the AI can build, not just talk.** A dedicated, isolated
  `sandbox` container (Debian slim + Python 3.12, Node 22, ffmpeg, git, zip,
  build-essential) runs commands inside `/workspace/<job_id>` and returns the
  result as a ZIP. Endpoints: `GET /v1/sandbox/status`,
  `POST /v1/sandbox/jobs`, `POST /v1/sandbox/jobs/{id}/approve`,
  `POST /v1/sandbox/jobs/{id}/exec`, `GET /v1/sandbox/jobs/{id}/files`,
  `GET /v1/sandbox/jobs/{id}/archive` (ZIP download), `DELETE /v1/sandbox/jobs/{id}`.
- **Command vetting before execution.** `backend/app/services/sandbox.py`
  classifies every command: container/host escape, privilege escalation, SSH,
  mount, `/proc`/`/sys` access and writes to `/etc` are **blocked**; network
  installs (`pip`/`npm`/`apt`), `git clone`, downloads and unknown hosts are
  **high risk** and require an approved job; everything else is low/medium. The
  runner enforces the same blocklist independently (defence in depth).
- **Approval gate, quotas and audit.** Jobs start `pending` and must be
  approved (`SANDBOX_REQUIRE_APPROVAL=true`); commands are limited to
  `SANDBOX_MAX_COMMANDS_PER_DAY` (60) per admin with a 120 s default / 600 s
  maximum timeout, 200 KB captured output and 25 MB uploads; every create /
  approve / exec / blocked / archive / delete lands in the audit log.
- **Dashboard → Builder & sandbox.** Runner status and tool inventory
  (python/node/npm/ffmpeg/git/zip), job list, live command console with risk and
  exit-code badges, one-click presets (static site, Python venv, npm project,
  ffmpeg render) and a **Download ZIP** button.
- **`sandbox/smoke_test.py`** — end-to-end assertions against a live runner
  (auth gate, project build, upload, traversal refusal, blocked commands,
  timeout, ZIP round trip, cleanup), wired into a new CI job that also proves
  the container runs non-root and bind-mounts nothing from the host.

### Notes / limits

- The sandbox is **not** a security boundary against a hostile operator — it is
  an admin-only tool that keeps AI-generated build steps away from the host,
  database and application secrets. It has outbound network access (needed for
  `pip`/`npm`/`git`), so treat installed packages like any other dependency.
- **ffmpeg is installed and can produce `.mp4`/`.webm`/`.mp3` files inside the
  sandbox**, but this release does not transcribe existing audio/video (that
  still needs a speech model).
- Generated builds commonly exceed 25 MB with `node_modules`; delete what you do
  not need (`rm -rf node_modules`) before downloading, or the archive returns a
  413 above `SANDBOX_MAX_ARCHIVE_MB` (500 MB).
- The image is ~1 GB and is built on first `docker compose up`; on a fresh VPS
  allow a few minutes.

## [1.0.6] — 2026-11-17

### Added

- **Image input (vision).** `POST /v1/chat/completions` accepts OpenAI-style
  content parts. The messages are converted to Ollama's `images` format for the
  local model, and when `model` is `auto` the router switches to
  `OLLAMA_VISION_MODEL` (default `qwen2.5vl:3b`) instead of sending images to a
  text-only model. Remote image URLs are refused (SSRF surface); only base64
  `data:` URLs are accepted, capped at `VISION_MAX_IMAGE_MB` (10 MB).
- **Playground page** in the dashboard: chat with the real endpoint, attach an
  image, pick a skill/model, see model/provider/tokens/latency, and a warning
  with the exact `ollama pull` command when the vision model is missing.
- **ZIP upload for the knowledge base**: archives are expanded and every
  supported member (`.pdf .txt .docx .md .html`) is indexed as its own document
  (max 50 files / 100 MB uncompressed, macOS metadata ignored, zip bombs
  rejected).
- Installer asks once about downloading the vision model and writes
  `OLLAMA_VISION_MODEL` / `VISION_MAX_IMAGE_MB` to `.env`.

### Notes / limits

- **`.7z` / `.rar`** are not supported (would add a native dependency); extract
  them and upload the files or a ZIP.
- **Video/audio (`mp4`, `mp3`)** are not transcribed — that needs a speech
  model (e.g. Whisper) and is a separate, much heavier workload on a 4 vCPU box.
- Vision quality on `qwen2.5vl:3b` is good for describing scenes, reading large
  text in images and simple questions; it is not a substitute for GPT-4o-class
  vision.

## [1.0.5] — 2026-11-17

### Added

- **Skills** — reusable behaviour presets: a named system prompt plus an
  optional temperature override, attachable to any request with
  `{"model":"auto","skill":"katsu-assistant"}`. Tenants manage their own skills;
  admins can publish global ones. New endpoints `GET/POST /v1/skills`,
  `PATCH/DELETE /v1/skills/{id}`; the prompt is injected as a `system` message
  before any RAG context, and Telegram/WhatsApp use the skill named `default`.
  Dashboard → **Skills** ships create/edit/delete, enable toggles and three
  starter templates.
- Alembic revision `c7a1f2d3e4b5` creates the `skills` table (the app also
  creates it on boot via `create_all`).

### Changed

- **Admin dashboard rebuilt** for clarity and density: grouped sidebar
  (Overview / AI / Knowledge / Access / Integrations / System), sticky top bar
  with the signed-in user, mobile drawer, a proper dark design system
  (tokens, tiles, badges, tables, empty states, skeletons, focus rings) and a
  redesigned login screen. The Overview page now shows requests, tokens, cost,
  local model state, system health, active API keys, skill count, quick actions
  and the latest requests.
- **Telegram setup from the dashboard**: a single "Set up everything" action
  saves the token, registers the webhook and re-checks the status — no SSH.
- Product name unified to **Katsu AI** in the UI, browser title and favicon.

### Fixed

- Dashboard: the top bar breadcrumb did not update on navigation.
- Skills with a duplicate name are rejected instead of silently shadowing each
  other.

## [1.0.4] — 2026-11-17

### Fixed

- **Signing in to the dashboard left the login card on screen.** The token was
  stored and the router navigated to `/`, but the `user` state in `App` was
  never updated, so the login route kept rendering — it looked like the login
  had hung. `Login` now reports the authenticated user to `App` (via
  `/v1/auth/me`, falling back to the submitted email), the button shows
  "Signing in…" and is disabled while the request is in flight.
- **Logging out did nothing**: `logout()` navigated to `/login`, which is not a
  route, and left `user` set. It now clears the token, the user state and
  returns to the login screen.
- **Telegram token could silently fail to save**: the field only saved on
  `blur` (unreliable on mobile) with no feedback. The page now has an explicit
  **Save token** button and a status card.

### Added

- `GET /v1/admin/telegram/status` — reports whether a bot token is stored, the
  bot identity (`getMe`), the registered webhook URL, pending updates and the
  last webhook error, plus the URL the webhook should point at. This answers
  "why is my bot offline": a Telegram bot has no presence state and only
  receives messages through a registered webhook (this stack does not poll).
- Telegram page: prefilled webhook URL from `API_DOMAIN`, per-action progress
  states, and buttons disabled until a token exists.

## [1.0.3] — 2026-11-17

### Fixed

- **Opening the API domain in a browser could download a file** instead of
  showing a page. `GET /` now returns a proper HTML landing page with an
  explicit `Content-Type: text/html; charset=utf-8`. The API domain now proxies
  `/` to the backend instead of answering with a static body whose content type
  was not guaranteed. `GET /v1` and `GET /v1/` return a redirect to `/docs`
  (`307` from the backend, `302` from Caddy) instead of an odd body.
- **Version string could drift**: the root endpoint still reported `1.0.0`
  while `/health` reported the current release. A single `app/version.py`
  constant now feeds the FastAPI app, `/health` and the landing page.
- **CORS was configured with `allow_origins=["*"]` and
  `allow_credentials=True`**, an invalid combination that makes browsers drop
  some responses. Credentials are now disabled (API clients use bearer tokens).
- **`katsu restart` without an argument** passed an empty service name to
  `docker compose restart` and always failed; it now restarts the whole stack.
  Added `katsu update`.
- **`uninstall.sh --purge` deleted everything inside `BACKUP_DIR`**, which could
  destroy unrelated files if the directory were shared. It now removes only
  `katsu-backup-*.tar.gz` archives.
- **Cloudflare helper created proxied (orange-cloud) A records** while telling
  operators to use DNS-only, which breaks ACME/streaming for the API. Records
  are now created DNS-only.
- **Installer accepted the same domain for API and dashboard**, which makes
  Caddy exit (two sites on one address) and takes the whole stack down. The
  wizard now re-prompts; non-interactive runs fail early with a clear message.
- **Installer allowed local AI *and* external providers to be disabled**, or
  `external` routing with no external provider — every chat request would fail.
  It now warns, offers to enable local AI, and falls back to `hybrid` routing.

### Added

- CI validates `deployment/Caddyfile` with the real `caddy` binary
  (`caddy validate`) so syntax/heredoc mistakes fail the build instead of
  crash-looping the proxy on the server.
- New tests: HTML landing page, `/v1` → `/docs` redirect, and `/health`
  version consistency (28 backend tests total).

## [1.0.2] — 2026-11-17

### Fixed

- **Fresh install aborted at the database step** with
  `container ai-katsu-db-1 is unhealthy`, then `dependency failed to start`.
  Root cause: `*.sql` in `.gitignore` excluded `database/init.sql`, so a fresh
  clone had no such file. Docker silently created a **directory** at the
  bind-mount path, and PostgreSQL's entrypoint failed with
  `psql: …/init.sql: error: could not read from input file: Is a directory`,
  killing the container before the healthcheck could pass. The database then
  restarted with the data directory already initialised, which is why
  `docker compose ps` later showed it "healthy" while the install had already
  been declared failed.
  - `database/init.sql` is now tracked (explicit `!database/init.sql`
    exception in `.gitignore`) and idempotently enables pgvector.
  - `docker-compose.yml` mounts the `./database` **directory** instead of a
    single file, so a missing script can no longer be turned into a directory.
  - `install.sh` recreates `database/init.sql` if it is ever missing before
    starting the database.
  - CI now fails when a host path mounted by compose is missing or untracked,
    and verifies `database/init.sql` exists and enables pgvector.

### Notes

- Existing installations are unaffected: the backend also runs
  `CREATE EXTENSION IF NOT EXISTS vector` on startup
  (`backend/app/database.py`). Only volumes initialised while the bug was
  present may lack the extension — fix with
  `docker compose exec -T db psql -U katsu -d katsu -c 'CREATE EXTENSION IF NOT EXISTS vector;'`.

## [1.0.1] — 2026-11-16

### Fixed

- **Installer crashed on a fresh server** (`KATSU_LOG_FILE: unbound variable`):
  the log path is now initialized with a default before use, with a `/tmp`
  fallback when `/var/log` is not writable.
- **Installer aborted while writing `.env`** when a key was not yet present:
  `env_get` now tolerates a missing key instead of failing under `set -e`
  (`installer/common.sh`, `backup.sh`, `restore.sh`, `status.sh`).
- **Initial API key handling**: the key is only reported when it matches
  `sk-katsu-…` and was actually saved; admin credentials are no longer passed as
  visible `docker compose exec -e` arguments.
- **Validation before writing `.env`**: backup retention must be numeric
  (falls back to 7) and backup paths must not contain spaces.
- **Rate limiting behind the proxy**: the limiter now keys on the first
  `X-Forwarded-For` entry (real client IP) instead of Caddy's container IP, so
  all clients no longer share one global bucket. Covered by a new test.
- **Status output**: disk usage no longer prints a duplicated unit; docs link
  points at the public API domain.
- Installer summary distinguishes a fresh install from an update-safe re-run
  when describing admin credentials.

## [1.0.0] — 2026-11-16

First complete release: self-hosted hybrid AI infrastructure for a single
Ubuntu 22.04 VPS (4 vCPU / 8 GB / no GPU).

### Added

**Inference**
- OpenAI-compatible API: `POST /v1/chat/completions` (streaming SSE +
  non-streaming), `GET /v1/models`, `POST /v1/embeddings`, `GET /v1/usage`,
  `GET /health`, `GET /healthz`, `/docs`.
- Local inference via Ollama with CPU-friendly defaults: Qwen2.5 1.5B/3B Q4,
  Llama 3.2 1B; one resident model, bounded concurrency, context cap, model
  pull/delete from the dashboard.
- Provider-agnostic external adapter (any OpenAI-compatible endpoint) with
  priority ordering, automatic fallback, timeouts, retries, token/cost tracking
  and encrypted credentials.
- Hybrid router: local-first for simple prompts, external-first for complex
  ones, per-key provider allow-lists, graceful `502` when no backend is
  available.

**Knowledge & memory**
- Persistent per-user memory (facts, preferences, projects, summaries) with
  search, export, expiry and per-user caps.
- RAG knowledge base on Postgres + pgvector: PDF/TXT/DOCX/MD/HTML extraction,
  chunking, deterministic local embeddings, tenant-isolated retrieval with
  citations, collections, global approved knowledge and duplicate fingerprints.
- Autonomous web research worker: curated RSS sources, SSRF-guarded fetching,
  injection sanitising, dedupe, summarisation, approval-gated indexing.
- Fine-tuning dataset management: JSONL import/validation/export, LoRA/QLoRA
  job configs, external GPU handoff.

**Access control**
- Multi-user accounts with super admin / admin / user roles.
- Hashed API keys (`sk-katsu-…`) with rotation, revocation, expiry, daily and
  monthly quotas, and provider allow-lists.
- Audit log, rate limiting, tenant isolation, upload validation.

**Integrations**
- Telegram Bot API webhook with `/start`, `/link`, `/reset`, per-user memory and
  quota reuse; webhook registration and test-send from the dashboard.
- WhatsApp Cloud API webhook with verification challenge, OPT IN/OUT handling,
  pending-link onboarding and test-send from the dashboard.

**Dashboard**
- 15 responsive dark-mode pages (Overview, Users, API Keys, Models, Providers,
  Usage Analytics, Knowledge Base, Web Learning, Memory, Fine-tuning, Telegram,
  WhatsApp, Security Logs, Backup, System Settings), all wired to real endpoints.

**Deployment & operations**
- One-command interactive installer (`sudo bash install.sh`) with system checks,
  Docker installation, DNS/Cloudflare automation, secret generation, admin
  seeding, model pull, HTTPS activation, health checks, initial API key and
  backup scheduling — idempotent and non-destructive on re-run.
- Maintenance scripts: `update.sh`, `backup.sh`, `restore.sh`, `status.sh`,
  `uninstall.sh`, `deployment/deploy.sh`, `scripts/katsu` CLI.
- Docker Compose stack with resource limits, internal-only data services, log
  rotation and Caddy automatic HTTPS.
- GitHub Actions CI: backend lint, 24 API tests, dashboard build, Docker image
  builds, composition validation, dependency audits, secret scan, shell checks.

### Security
- HTTPS/HSTS via Caddy; only 22/80/443 published.
- bcrypt passwords, SHA-256 API-key hashes, encrypted provider secrets.
- SSRF protections (private/metadata address rejection, redirect limits, size
  and time caps), prompt-injection sanitising for fetched content.
- Secret masking in the settings API with masked-write protection.
- Non-root backend container; no Docker socket mounted.

### Known limitations
- Embeddings use a deterministic hashing encoder (no neural encoder bundled).
- No MFA/TOTP; no headless browser research; no horizontal scaling.
- Alembic ships an autogenerated initial revision (verified against a fresh
  database); generate a new revision for every future schema change.
- Live third-party verification (Ollama generation, Telegram/WhatsApp delivery,
  Let's Encrypt, restore drill) must be performed on the VPS — see
  `docs/TESTING.md`.
