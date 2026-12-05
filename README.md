# KATSU AI Autopilot

**Self-hosted Hybrid AI infrastructure** — one OpenAI-compatible API, local CPU
inference plus external providers, persistent memory, RAG knowledge, autonomous
web research, multi-user API keys and an admin
dashboard. Built to run on a single **UpCloud Ubuntu 22.04 VPS (4 vCPU / 8 GB /
no GPU)** with Docker Compose.

```bash
# on a fresh Ubuntu 22.04 VPS
git clone <your-repo-url> katsu-ai && cd katsu-ai
sudo bash install.sh
```

The installer runs a guided wizard (domains, admin, AI, learning and backup), installs Docker, builds everything, pulls one Qwen model, provisions
HTTPS with Caddy and prints your API URL, dashboard URL and initial API key.

---

## Video Studio integration foundation

An opt-in **Video Studio** page now extends the existing dashboard: persistent
video templates, reviewed editing plans, native Abekyo project JSON, media
forwarding and request-scoped server-render progress/download. Abekyo remains an
external service; no changes are made to its repository.

**This is the first implementation increment, not a completed autonomous video
system.** Video metadata/clip choices are currently caller-declared. Automatic
video understanding, trend discovery, subject-aware reframing, durable rendering,
project reopening in the upstream UI and multi-VPS/UpCloud orchestration remain
unimplemented or externally blocked. Editor integration is disabled by default.

- [Repository and external-editor audit](docs/VIDEO_AUDIT.md)
- [Implemented API, contracts, limitations and deployment](docs/VIDEO_INTEGRATION.md)
- [Actual test results and unverified capabilities](docs/VIDEO_TEST_RESULTS.md)

## Table of contents

- [What you get](#what-you-get)
- [Architecture](#architecture)
- [Quick start](#quick-start)
- [Using the API](#using-the-api)
- [Repository layout](#repository-layout)
- [Configuration](#configuration)
- [Operations](#operations)
- [Security](#security)
- [Testing status](#testing-status)
- [Documentation](#documentation)

---

## What you get

| Capability | Implementation |
| --- | --- |
| **Local AI** | Ollama (Qwen2.5 1.5B/3B Q4, Llama 3.2 1B), one active model by default, managed from the dashboard |
| **External AI** | Provider-agnostic OpenAI-compatible adapter: priority, fallback, retry, timeouts, per-key permissions, token + cost tracking |
| **Intelligent router** | Hybrid policy: local for simple chat, external for complex reasoning; automatic fallback; bounded Ollama concurrency |
| **OpenAI-compatible API** | `POST /v1/chat/completions` (stream + non-stream), `GET /v1/models`, `POST /v1/embeddings`, `GET /v1/usage`, `GET /v1/health` |
| **Persistent memory** | Per-user facts, preferences, project context, summaries; semantic search, export, expiry, retention limits |
| **RAG knowledge base** | PDF / TXT / DOCX / MD / HTML ingestion, chunking, embeddings, tenant-isolated vector search with citations |
| **AI builder** | Ask in plain language → the agent writes the project, installs the packages it needs (vetted), and returns a **ZIP** (dashboard or API); ffmpeg renders video |
| **Builder sandbox** | Isolated container (Python, Node, ffmpeg, git) where the AI builds a project or renders video and returns it as a **ZIP**; commands are vetted, approval-gated, quota-limited and audited |
| **Vision** | OpenAI `image_url` content parts → local multimodal model (auto-routed, base64 only, 10 MB cap); Playground page for testing |
| **Skills** | Named system prompts (per-user or global) attachable per request with `"skill": "name"`; managed from Dashboard → Skills |
| **Autonomous research** | RSS/docs/news sources, SSRF-safe fetching, prompt-injection sanitising, dedupe, approval-gated indexing — **never** touches model weights |
| **Multi-user auth** | Super admin / admin / user roles, hashed API keys (`sk-katsu-…`), rotation, expiry, daily/monthly quotas, audit log |
| **Admin dashboard** | responsive dark-mode pages, every control wired to a real endpoint |
| **Installer & ops** | Idempotent `install.sh`, `update.sh`, `backup.sh`, `restore.sh`, `status.sh`, `uninstall.sh`, controlled `deployment/deploy.sh` |
| **Security** | HTTPS via Caddy, bcrypt passwords, SHA-256 key hashes, encrypted provider secrets, rate limits, SSRF guards, tenant isolation, only 22/80/443 exposed |
| **CI** | GitHub Actions: lint, tests, dashboard build, Docker build, dependency audit, secret scan, shell validation |

## Architecture

```
                       Internet
                          │  80/443 only
                   ┌──────▼───────┐
                   │    Caddy     │  automatic HTTPS
                   └──┬────────┬──┘
        /v1, /health  │        │  dashboard (SPA)
              ┌───────▼──┐  ┌──▼─────────┐
              │ FastAPI  │  │  nginx     │
              │ backend  │◄─┤  dashboard │  proxies /v1 to backend
              └──┬──┬──┬─┘  └────────────┘
     ┌───────────┘  │  └────────────┐
┌────▼─────┐  ┌─────▼────┐  ┌───────▼──────┐
│ Postgres │  │  Redis   │  │    Ollama    │  private Docker network
│ pgvector │  │  cache   │  │ CPU infer.   │  (no published ports)
└──────────┘  └──────────┘  └──────────────┘
                    ▲
             ┌──────┴──────────┐
             │ research-worker │  autonomous learning loop
             └─────────────────┘
```

Request flow for `POST /v1/chat/completions`:

1. Bearer auth (JWT or `sk-katsu-…` API key) → quota check → rate limit.
2. RAG retrieval for the user's accessible collections + memory context.
3. Router picks local Ollama or an external provider (priority, fallback,
   complexity keywords, user/provider permissions).
4. Response streamed or returned; tokens, cost and usage recorded; audit entry.

## Quick start

**Requirements:** Ubuntu 22.04 LTS, x86_64, 2+ vCPU (4 recommended), 8 GB RAM,
20 GB disk, root access, two DNS records (API + dashboard) pointing at the VPS.

```bash
sudo bash install.sh
```

Then:

```bash
curl https://ai-api.example.com/v1/chat/completions \
  -H "Authorization: Bearer $KATSU_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"Hello KATSU"}]}'
```

Download the live OpenAPI schema or API guide from the dashboard, or use
`GET /v1/docs/openapi.json` (JSON) and `GET /v1/docs/api.md` (Markdown).
Both are generated from the running app; the schema can be imported into
OpenAPI-compatible tools.

Full walkthrough (including manual DNS, Cloudflare automation, non-interactive
mode and troubleshooting): **[INSTALL.md](INSTALL.md)**.

## Using the API

OpenAI SDKs work by pointing `base_url` at `https://<API_DOMAIN>/v1`:

```python
from openai import OpenAI

client = OpenAI(base_url="https://ai-api.example.com/v1", api_key="sk-katsu-...")
print(client.chat.completions.create(
    model="auto",
    messages=[{"role": "user", "content": "Summarise our uploaded handbook"}],
).choices[0].message.content)
```

Complete endpoint reference with request/response examples:
**[API.md](API.md)**.

### Using the API from the browser or from an AI

- **Human, no curl:** open `https://<API_DOMAIN>/docs`, click **Authorize**,
  paste an `sk-katsu-…` key from Dashboard → API keys, then use **Try it out** on
  any endpoint. The bearer scheme is declared in the schema, so the button and
  the lock icons are there.
- **AI assistant:** point it at `https://<API_DOMAIN>/llms.txt` (plain text:
  auth, flow, endpoints, status machine, errors, limits) and
  `/openapi.json`. **[docs/AGENT_API.md](docs/AGENT_API.md)** has the full
  request *and* response bodies, plus `scripts/katsu_client.py` (stdlib reference
  client). Never paste a key into a chat; generate code that reads
  `KATSU_API_KEY` from the environment.

## Repository layout

```
.
├── backend/            FastAPI app, services, routers, workers, tests, Alembic
├── sandbox/            isolated build runner (Dockerfile, runner.py, smoke test)
├── dashboard/          React + Vite admin UI and nginx image
├── installer/          installer helper modules (common, wizard, cloudflare)
├── deployment/         Caddyfile + controlled deploy script
├── database/           PostgreSQL/pgvector init SQL
├── scripts/            operator CLI (`scripts/katsu`)
├── tests/              post-deploy HTTP smoke tests
├── docs/               architecture, operations, testing, migration
├── workers/            notes on background workers
├── .github/workflows/  CI pipeline
├── docker-compose.yml  full stack definition
├── install.sh update.sh backup.sh restore.sh status.sh uninstall.sh
└── README.md INSTALL.md API.md SECURITY.md CHANGELOG.md
```

## Configuration

All runtime configuration lives in `.env` (mode `600`, created by the
installer, never committed). Edit `.env` and restart the relevant containers to apply changes. See
[`.env.example`](.env.example) for available keys.

External providers are disabled by default. To use one, set `ENABLE_EXTERNAL=true`
in `.env`, choose `ROUTER_DEFAULT=hybrid` or `external`, and restart the backend.
`ROUTER_DEFAULT=local` never falls back to an external provider, even if one is enabled.
Existing installations should review these flags when updating.

Key knobs:

| Variable | Default | Purpose |
| --- | --- | --- |
| `ROUTER_DEFAULT` | `hybrid` | `local`, `external` or `hybrid` routing |
| `OLLAMA_DEFAULT_MODEL` | `qwen2.5:3b` | active local model |
| `OLLAMA_MAX_CONCURRENT` | `1` | CPU-bounded inference queue |
| `OLLAMA_NUM_THREADS` | `3` | CPU threads per local inference |
| `RESEARCH_INTERVAL_HOURS` | `6` | autonomous learning cadence |
| `RESEARCH_REQUIRE_APPROVAL` | `true` | admin approves new knowledge |
| `MEMORY_RETENTION_DAYS` | `90` | memory expiry |
| `BACKUP_RETENTION_DAYS` | `7` | local backup retention |
| `SANDBOX_TOKEN` | generated | shared secret between backend and the sandbox runner; empty disables the sandbox |
| `SANDBOX_REQUIRE_APPROVAL` | `true` | jobs must be approved before commands run |
| `SANDBOX_MAX_COMMANDS_PER_DAY` | `60` | per-admin daily command budget |
| `SANDBOX_AUTO_APPROVE` | `true` | safe commands + vetted installs run without asking |
| `BUILD_DAILY_LIMIT` | `5` | AI builds per user per 24 h |
| `BUILD_MAX_STEPS` | `12` | commands per build plan |

## Operations

```bash
./status.sh                 # services, health, resources, last backup
sudo ./backup.sh            # database + uploads + config archive
sudo ./restore.sh           # guided restore (safety backup first)
sudo ./update.sh --ref v1.0.0
sudo ./uninstall.sh         # keeps data; --purge wipes it (double confirm)
./scripts/katsu logs backend
```

Details, migration to a new VPS and log rotation: **[docs/OPERATIONS.md](docs/OPERATIONS.md)**.

## Security

HTTPS only, bcrypt password hashing, SHA-256 API-key hashes (raw key shown
once), HMAC-derived encrypted provider credentials (without authentication), per-key quotas, tenant
isolation, SSRF allow/block lists with private-IP rejection, upload validation,
prompt-injection sanitising for fetched content, rate limiting, audit logging and
a firewall that exposes only 22/80/443.

Read the full threat model and hardening guide: **[SECURITY.md](SECURITY.md)**.

## Testing status

The current local run passed 106 backend tests (7 real-sandbox tests skipped),
the dashboard build and shell syntax checks. Full Compose, live inference and a
VPS backup/restore have not been verified in this environment. See the test
matrix before production deployment.

Everything that was *not* verified is listed explicitly in
**[docs/TESTING.md](docs/TESTING.md)**, together with the exact commands to
verify it on your VPS.

## Documentation

| Document | Contents |
| --- | --- |
| [INSTALL.md](INSTALL.md) | Installer walkthrough, DNS, manual install, troubleshooting |
| [API.md](API.md) | Complete API reference with examples; how to use **Authorize** on `/docs` |
| [docs/AGENT_API.md](docs/AGENT_API.md) | Guide written for AI agents: commands **and** full responses, streaming, builds, errors, limits |
| [SECURITY.md](SECURITY.md) | Threat model, hardening, secret handling |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, data model, routing, RAG & research design |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | Backup/restore/update, monitoring, migration |
| [docs/TESTING.md](docs/TESTING.md) | Test matrix, executed vs. untested items |
| [docs/MIGRATION.md](docs/MIGRATION.md) | Move the stack to a new VPS |
| [CHANGELOG.md](CHANGELOG.md) | Release history |
| `/llms.txt`, `/v1/meta`, `/openapi.json`, `/v1/docs/openapi.json` | Machine-readable self-description served by the API (read these before writing client code) |

## License / support

Delivered for the KATSU AI project owner. Review the pull request, then deploy
an approved tag with `deployment/deploy.sh` or run `install.sh` on the VPS.

### Removed features and existing data

Telegram, WhatsApp and the unfinished fine-tuning job workflow are no longer exposed.
Existing database tables, settings and dataset files are **not automatically deleted**;
back them up before manually cleaning legacy data. Old integration credentials in an
existing `.env` or settings table are not removed automatically: revoke them at the
provider and remove them from those stores if no longer needed.
