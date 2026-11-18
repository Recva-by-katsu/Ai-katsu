# KATSU AI Autopilot

**Self-hosted Hybrid AI infrastructure** — one OpenAI-compatible API, local CPU
inference plus external providers, persistent memory, RAG knowledge, autonomous
web research, multi-user API keys, Telegram/WhatsApp bots and a 15-page admin
dashboard. Built to run on a single **UpCloud Ubuntu 22.04 VPS (4 vCPU / 8 GB /
no GPU)** with Docker Compose.

```bash
# on a fresh Ubuntu 22.04 VPS
git clone <your-repo-url> katsu-ai && cd katsu-ai
sudo bash install.sh
```

The installer runs a guided wizard (domains, admin, AI, learning, integrations,
backup), installs Docker, builds everything, pulls one Qwen model, provisions
HTTPS with Caddy and prints your API URL, dashboard URL and initial API key.

---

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
| **AI builder** | Ask in plain language → the agent writes the project, installs the packages it needs (vetted), and returns a **ZIP** (dashboard, API, or Telegram `/build`); ffmpeg renders video |
| **Builder sandbox** | Isolated container (Python, Node, ffmpeg, git) where the AI builds a project or renders video and returns it as a **ZIP**; commands are vetted, approval-gated, quota-limited and audited |
| **Vision** | OpenAI `image_url` content parts → local multimodal model (auto-routed, base64 only, 10 MB cap); Playground page for testing |
| **Skills** | Named system prompts (per-user or global) attachable per request with `"skill": "name"`; managed from Dashboard → Skills, also used by Telegram/WhatsApp via the `default` skill |
| **Autonomous research** | RSS/docs/news sources, SSRF-safe fetching, prompt-injection sanitising, dedupe, approval-gated indexing — **never** touches model weights |
| **Fine-tuning workflow** | JSONL dataset import/validation/export, LoRA/QLoRA job configs, external GPU handoff, artifact registry |
| **Multi-user auth** | Super admin / admin / user roles, hashed API keys (`sk-katsu-…`), rotation, expiry, daily/monthly quotas, audit log |
| **Chat integrations** | Official Telegram Bot API webhook + WhatsApp Cloud API webhook with opt-in handling and account linking |
| **Admin dashboard** | 19 responsive dark-mode pages, every control wired to a real endpoint |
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
  client) and `integrations/telegram/bot_ai.py` (bot that runs where the key
  lives). Never paste a key into a chat; generate code that reads
  `KATSU_API_KEY` from the environment.

## Repository layout

```
.
├── backend/            FastAPI app, services, routers, workers, tests, Alembic
├── sandbox/            isolated build runner (Dockerfile, runner.py, smoke test)
├── dashboard/          React + Vite admin UI (19 pages) and nginx image
├── installer/          installer helper modules (common, wizard, cloudflare)
├── deployment/         Caddyfile + controlled deploy script
├── database/           PostgreSQL/pgvector init SQL
├── integrations/       Telegram and WhatsApp examples & guides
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
installer, never committed). Settings saved from the dashboard take precedence
over `.env` for integration credentials. See [`.env.example`](.env.example) for
every key.

Key knobs:

| Variable | Default | Purpose |
| --- | --- | --- |
| `ROUTER_DEFAULT` | `hybrid` | `local`, `external` or `hybrid` routing |
| `OLLAMA_DEFAULT_MODEL` | `qwen2.5:1.5b` | active local model |
| `OLLAMA_MAX_CONCURRENT` | `2` | CPU-bounded inference queue |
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
once), AES/HMAC-encrypted provider credentials, per-key quotas, tenant
isolation, SSRF allow/block lists with private-IP rejection, upload validation,
prompt-injection sanitising for fetched content, rate limiting, audit logging and
a firewall that exposes only 22/80/443.

Read the full threat model and hardening guide: **[SECURITY.md](SECURITY.md)**.

## Testing status

- **Executed:** 103 backend tests collected — 96 run without external services
  and 7 drive the real sandbox runner end-to-end (website build, package
  install, video render, blocked commands); the default suite is also re-run
  with the pinned dependency set on Python 3.12 in CI. Plus: dashboard
  production build, Alembic upgrade chain on an empty database, and a live HTTP
  smoke of the API including a full build → ZIP download.
- **Executed in CI:** both Docker images build, the backend container boots and
  answers `/healthz` + `/health` + `/openapi.json` as a non-root user, the
  dashboard container serves the SPA, and the sandbox image is built, booted and
  smoke-tested (non-root, no host bind mounts, ZIP round trip).
- **Not executed in this environment:** full Compose bring-up of all eight
  services, real Ollama generation, live Telegram/WhatsApp delivery, Let's
  Encrypt issuance, restore on a fresh VPS — no Docker daemon on the build host,
  no model runtime and no provider credentials were available.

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
| `/llms.txt`, `/v1/meta`, `/openapi.json` | Machine-readable self-description served by the API (read these before writing client code) |

## License / support

Delivered for the KATSU AI project owner. Review the pull request, then deploy
an approved tag with `deployment/deploy.sh` or run `install.sh` on the VPS.
