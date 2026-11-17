# KATSU AI — API reference

Base URL: `https://<API_DOMAIN>/v1`

All endpoints require `Authorization: Bearer <token>` where `<token>` is either

* a **JWT** from `POST /auth/login` (dashboard/admin use), or
* a **KATSU API key**: `sk-katsu-…` (created once, stored hashed).

OpenAPI/Swagger UI is served at `https://<API_DOMAIN>/docs`.

### Trying calls from the browser (the Authorize button)

`/docs` declares an HTTP bearer scheme, so Swagger UI shows an **Authorize**
button at the top right:

1. Dashboard → **API keys** → *Create* → copy the `sk-katsu-…` value once.
2. Open `https://<API_DOMAIN>/docs`, click **Authorize**, paste the key
   (without the word `Bearer`), click **Authorize** again.
3. Expand any endpoint → **Try it out** → **Execute**. The `Authorization`
   header is added for you; every later request on the page keeps it.

A JWT from `/auth/login` works in the same box if you prefer. The key is kept
in the browser tab only — nobody else sees it.

### Entry points for AI agents

A coding assistant cannot paste a key into a chat, so the API publishes
machine-readable descriptions it can read *before* it writes code:

| Path | What it contains |
| --- | --- |
| `GET /llms.txt` | Plain-text guide: auth, core flow, exact endpoints (generated from the live schema), status machine, errors, limits, the rules about secrets |
| `GET /openapi.json` | OpenAPI 3.1 with `components.securitySchemes.HTTPBearer` and per-operation `security`, so generated clients are correct |
| `GET /v1/meta` | JSON: version, auth schemes, `capabilities[]`, `docs{}` links, `limits{}`, `endpoints[]` with `auth: true/false` |

`docs/AGENT_API.md` in this repository is the long form (full request *and*
response bodies, streaming, vision, builds, errors, limits, and a Telegram bot
that keeps the key on the server). `scripts/katsu_client.py` is a stdlib
reference client an agent can copy.

> Never put an API key in a prompt or a chat log. Generate code that reads
> `KATSU_API_KEY` from the environment and run it where the key already lives.
> If a key was pasted into a chat, revoke it (Dashboard → API keys → *Revoke*)
> and create a new one.

Human-friendly entry points (not part of the JSON API):

| Path | Response |
| --- | --- |
| `GET /` | HTML landing page with links to the docs, health and models (`text/html`, never a file download) |
| `GET /v1` and `GET /v1/` | `307` redirect to `/docs` |
| `GET /health` | JSON health + version |
| `GET /llms.txt` | Plain-text agent guide (`text/plain`, `Cache-Control: no-store`) |
| `GET /v1/meta` | Capabilities + endpoint index (public JSON) |

---

## Contents

1. [Conventions](#conventions)
2. [Authentication & users](#authentication--users)
3. [API keys](#api-keys)
4. [Inference](#inference)
5. [Embeddings](#embeddings)
6. [Usage](#usage)
7. [Persistent memory](#persistent-memory)
8. [Knowledge base (RAG)](#knowledge-base-rag)
9. [Admin: providers & models](#admin-providers--models)
10. [Admin: web research](#admin-web-research)
11. [Admin: fine-tuning](#admin-fine-tuning)
12. [Admin: settings, logs, backup](#admin-settings-logs-backup)
13. [Messaging integrations](#messaging-integrations)
14. [AI builder (request → ZIP)](#ai-builder-request--zip)
15. [Sandbox (build & ship a ZIP)](#sandbox-build--ship-a-zip)
16. [Health](#health)
17. [Errors & limits](#errors--limits)

---

## Conventions

* JSON request/response unless noted (multipart for uploads).
* Timestamps are ISO-8601 UTC.
* Errors: `{"detail": "message"}` with an HTTP status code.
* Streaming uses Server-Sent Events (`data: {...}\n\n`, terminated by `data: [DONE]`).
* IDs are UUID strings.

---

## Authentication & users

### POST /auth/login

```bash
curl -X POST https://ai-api.example.com/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"admin@example.com","password":"••••••••"}'
```

```json
{ "access_token": "eyJhbGciOi...", "token_type": "bearer" }
```

JWT lifetime: 24 h (`jwt_expire_minutes`). `401` on bad credentials,
`403` when the account is disabled.

### GET /auth/me

Returns the current user: `{id, email, role, is_active, display_name}`.

### Admin user management

| Method | Path | Body |
| --- | --- | --- |
| GET | `/admin/users` | — |
| POST | `/admin/users` | `{email, password (≥8), role: super_admin\|admin\|user, display_name}` |
| PATCH | `/admin/users/{user_id}` | `{role?, is_active?, display_name?}` |

Admin role required. Roles:

* `super_admin` — everything, including other admins.
* `admin` — tenant-wide visibility, providers, research, settings, logs.
* `user` — own API keys, memory, documents; can use global knowledge.

---

## API keys

Keys are `sk-katsu-` + random; only the SHA-256 hash and a prefix are stored.
The raw key is returned **once** at creation/rotation.

| Method | Path | Body / Notes |
| --- | --- | --- |
| POST | `/api-keys` | `{name, daily_limit, monthly_limit, expires_in_days?, allowed_providers: []}` → includes `raw_key` |
| GET | `/api-keys` | Lists own keys (admins: all) |
| POST | `/api-keys/{id}/revoke` | 204, key disabled |
| POST | `/api-keys/{id}/rotate` | New raw key, old key invalid immediately |

`allowed_providers` restricts which external providers a key may use
(`[]` = all). Quotas are counted per key and reset daily/monthly.

---

## Inference

### GET /models

OpenAI-compatible model list: installed Ollama models, every model from enabled
providers, plus the virtual `auto` (router) model.

```json
{"object":"list","data":[{"id":"qwen2.5:1.5b","object":"model","owned_by":"ollama"},
                          {"id":"auto","object":"model","owned_by":"katsu-router"}]}
```

### POST /chat/completions

```json
{
  "model": "auto",
  "messages": [{"role": "user", "content": "Explain pgvector in one paragraph"}],
  "temperature": 0.7,
  "max_tokens": 512,
  "stream": false,
  "use_rag": false,
  "collection": null,
  "top_k": 5
}
```

* `model`: `auto` (router), a local model name, or a provider model id.
* `use_rag`: inject retrieved knowledge into a system message and return
  citations. Retrieval is tenant-isolated (own documents + approved global).
* `stream`: SSE chunks in OpenAI format.

Response (non-stream):

```json
{
  "id": "chatcmpl-9f2c…",
  "object": "chat.completion",
  "created": 1730000000,
  "model": "qwen2.5:1.5b",
  "choices": [{"index": 0, "message": {"role": "assistant", "content": "…"}, "finish_reason": "stop"}],
  "usage": {"prompt_tokens": 42, "completion_tokens": 180, "total_tokens": 222},
  "provider": "ollama",
  "citations": []
}
```

Streaming example:

```bash
curl -N https://ai-api.example.com/v1/chat/completions \
  -H "Authorization: Bearer $KATSU_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"auto","stream":true,"messages":[{"role":"user","content":"hello"}]}'
```

RAG example:

```bash
curl -X POST .../v1/chat/completions \
  -H "Authorization: Bearer $KATSU_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"auto","use_rag":true,"collection":"handbook",
       "messages":[{"role":"user","content":"What is the leave policy?"}]}'
```

Routing behaviour (`ROUTER_DEFAULT`):

| Policy | Behaviour |
| --- | --- |
| `hybrid` | Local for simple prompts, external for complexity keywords (reason, analyze, code, debug, refactor, math, proof, plan) |
| `local` | Always local; error `502` if unavailable |
| `external` | Always external providers by priority |

Fallback (`ROUTER_FALLBACK=true`) tries local, then providers in priority order,
then the next provider on timeout/error. Streaming prefers local, then the
highest-priority provider. Usage and estimated cost are recorded for every call.

---

## Vision (images)

Send OpenAI-style content parts; when `model` is `auto` the router switches to
the configured vision model (`OLLAMA_VISION_MODEL`, default `qwen2.5vl:3b`):

```bash
curl -s https://<API_DOMAIN>/v1/chat/completions \
  -H "Authorization: Bearer $KATSU_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"auto","messages":[{"role":"user","content":[
        {"type":"text","text":"apa isi gambar ini?"},
        {"type":"image_url","image_url":{"url":"data:image/jpeg;base64,..."}}]}]}'
```

Rules: images must be base64 `data:` URLs (remote URLs are refused to block
SSRF), max 10 MB each (`VISION_MAX_IMAGE_MB`), supported formats are whatever
the vision model accepts (JPEG/PNG/WebP). Text-only requests keep using the
default model. Pull the model once:
`docker compose exec ollama ollama pull qwen2.5vl:3b`.

## Embeddings

### POST /embeddings

```json
{"input": "katsu", "model": "embedding"}
```

`input` may be a string or array. Returns L2-normalised 384-dim vectors from the
deterministic local hash embedder (no external calls, CPU-cheap):

```json
{"object":"list","data":[{"object":"embedding","index":0,"embedding":[0.031,…]}],
 "model":"embedding","usage":{"prompt_tokens":2,"total_tokens":2}}
```

---

## Usage

### GET /usage

```json
{
  "total_requests": 128,
  "total_tokens": 84210,
  "total_cost": 0.0412,
  "by_day": [{"date": "2026-11-16", "requests": 12, "tokens": 9001, "cost": 0.003}],
  "recent": [{"id":"…","model":"qwen2.5:1.5b","provider":"ollama","total_tokens":222,
              "estimated_cost":0.0,"endpoint":"/chat/completions","created_at":"…"}]
}
```

Admins see all users; users see their own records.

---

## Persistent memory

| Method | Path | Body / Query |
| --- | --- | --- |
| POST | `/memory` | `{kind: fact\|preference\|project\|summary, content, expires_in_days?}` |
| GET | `/memory?q=&kind=` | semantic/keyword search |
| DELETE | `/memory/{id}` | 204 |
| GET | `/memory/export` | JSON export of the caller's memory |

Limits: `memory_max_entries_per_user` (default 1000), retention
`MEMORY_RETENTION_DAYS` (expired entries purged lazily). Memory is strictly
per user — no cross-tenant reads.

---

## Skills (reusable system prompts)

A skill is a named system prompt with an optional temperature override. Attach
it to any chat request with `"skill": "<name or id>"`; the prompt is prepended
as a `system` message (before any RAG context) and its temperature wins over the
request value when set. Global skills (`user_id` NULL, admin-created) are shared
with every tenant.

### GET /skills
List the caller's skills plus global ones.

### POST /skills
```json
{"name": "katsu-assistant", "description": "Asisten umum",
 "system_prompt": "Kamu adalah Katsu AI…", "temperature": 0.4, "is_global": false}
```
`409` when the name already exists, `400` when name/prompt is empty or the prompt
exceeds 8000 characters, `403` when a non-admin tries `is_global: true`.

### PATCH /skills/{id} · DELETE /skills/{id}
Update fields (`name`, `description`, `system_prompt`, `temperature`,
`is_enabled`) or delete. Tenants can only touch their own skills; admins can
manage all of them.

### Using a skill
```bash
curl -s https://<API_DOMAIN>/v1/chat/completions \
  -H "Authorization: Bearer $KATSU_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"auto","skill":"katsu-assistant","messages":[{"role":"user","content":"Halo"}]}'
```
`404` for an unknown skill, `400` when the skill is disabled. Telegram and
WhatsApp automatically use the enabled skill named `default` when it exists.

## Knowledge base (RAG)

### POST /knowledge/upload (multipart)

Accepts `.pdf .txt .docx .md .markdown .html .htm` and `.zip` archives. A ZIP is
expanded and every supported member is indexed as its own document (max 50
files, max 100 MB uncompressed, macOS metadata ignored). `.7z`, `.rar` and
media files (`mp4`, `mp3`) are **not** supported.

```bash
curl -X POST https://ai-api.example.com/v1/knowledge/upload \
  -H "Authorization: Bearer $KATSU_API_KEY" \
  -F "file=@handbook.pdf" -F "collection=handbook" -F "is_global=false"
```

* Types: `.pdf .txt .docx .md .markdown .html .htm`
* Max size: `MAX_UPLOAD_MB` (default 25 MB)
* Response: `{id, title, chunks, collection, fingerprint}`
* `is_global=true` requires admin; global docs are visible to all approved users.
* Duplicate content is detected via a fingerprint.

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/knowledge?collection=&q=` | list accessible documents |
| GET | `/knowledge/search?q=&top_k=&collection=` | vector search with scores |
| POST | `/knowledge/{id}/approve` | admin: approve research-sourced knowledge |
| DELETE | `/knowledge/{id}` | owner or admin |

Retrieval is scoped to the caller: their own documents plus approved global
knowledge (admins see everything).

---

## Admin: providers & models

### Providers

| Method | Path |
| --- | --- |
| GET | `/admin/providers` |
| POST | `/admin/providers` |
| PATCH | `/admin/providers/{id}` |
| DELETE | `/admin/providers/{id}` |
| POST | `/admin/providers/{id}/test` |

Create body:

```json
{
  "name": "openrouter",
  "kind": "openai_compatible",
  "base_url": "https://openrouter.ai/api/v1",
  "api_key": "sk-or-…",
  "models": ["openai/gpt-4o-mini"],
  "priority": 1,
  "is_enabled": true,
  "timeout_seconds": 60,
  "max_retries": 2,
  "cost_per_1k_input": 0.00015,
  "cost_per_1k_output": 0.0006
}
```

API keys are encrypted at rest and never returned in responses.

### Local models (Ollama)

| Method | Path | Body |
| --- | --- | --- |
| GET | `/admin/models` | — (installed + configured default) |
| POST | `/admin/models/pull` | `{"model": "qwen2.5:1.5b"}` |
| DELETE | `/admin/models/{model}` | — |

One model stays resident (`OLLAMA_MAX_LOADED_MODELS=1`) to fit 8 GB RAM.

---

## Admin: web research

| Method | Path | Body / Notes |
| --- | --- | --- |
| GET | `/admin/research/sources` | list (seeded with curated RSS feeds) |
| POST | `/admin/research/sources` | `{url, kind: website\|rss\|docs, trust_level}` — SSRF-validated |
| DELETE | `/admin/research/sources/{id}` | — |
| POST | `/admin/research/run` | run a cycle immediately |
| GET | `/admin/research/runs` | recent runs with counts + errors |

Rules enforced by the fetcher: public hosts only (no private IPs, no cloud
metadata `169.254.169.254`), 20 s timeout, 2 MB cap, 3 redirects, HTML/RSS
extraction, injection sanitising, dedupe by fingerprint. With
`RESEARCH_REQUIRE_APPROVAL=true` new documents are stored but not searchable
until approved.

---

## Admin: fine-tuning

| Method | Path | Body / Notes |
| --- | --- | --- |
| GET | `/admin/finetune/datasets` | list datasets |
| POST | `/admin/finetune/datasets` | `{name, version}` |
| POST | `/admin/finetune/datasets/{id}/import` | multipart JSONL, validated |
| GET | `/admin/finetune/datasets/{id}/export` | JSONL download |
| GET | `/admin/finetune/jobs` | training job records |
| POST | `/admin/finetune/jobs` | `{name, dataset_id?, method: lora\|qlora, base_model, config}` |

Training does **not** run on the VPS. Jobs produce a configuration + dataset for
external GPU infrastructure; import the resulting artifact as a new model in
your serving stack.

---

## Admin: settings, logs, backup

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/admin/settings` | key/value store; secrets returned as `********` |
| PUT | `/admin/settings` | `{key, value}`; sending `********` keeps the stored secret |
| GET | `/admin/logs?limit=100` | audit log (max 500) |
| POST | `/admin/backup` | triggers host script if mounted, else explains |
| GET | `/admin/backup/export` | portable JSON dump of all tables (attachment) |

Settings stored here override `.env` for integration credentials
(`telegram_bot_token`, `whatsapp_access_token`, …) without a restart.

---

## Messaging integrations

| Method | Path | Notes |
| --- | --- | --- |
| POST | `/telegram/webhook` | Telegram Bot API updates (secret header enforced if configured) |
| POST | `/whatsapp/webhook` | WhatsApp Cloud API messages |
| GET | `/whatsapp/webhook` | Meta verification challenge |
| GET | `/admin/telegram/links` | linked Telegram users |
| DELETE | `/admin/telegram/links/{id}` | unlink |
| POST | `/admin/telegram/test` | `{chat_id, text?}` real Bot API send |
| POST | `/admin/telegram/set-webhook` | `{url}` registers webhook |
| GET | `/admin/whatsapp/links` | numbers + opt-in state |
| DELETE | `/admin/whatsapp/links/{id}` | unlink |
| POST | `/admin/whatsapp/test` | `{to, text?}` real Cloud API send |

See `integrations/telegram/README.md` and `integrations/whatsapp/README.md`.

---

## AI builder (request → ZIP)

The part end users actually use: they ask for a project, the agent builds it on
the VPS and the result comes back as a **ZIP**. Every command is vetted
(see [Sandbox](#sandbox-build--ship-a-zip)); safe installs run automatically.

### GET /builds/status

```json
{"enabled": true, "planner": "llm+templates", "kinds": ["auto","website","video","script"],
 "max_steps": 12, "step_timeout": 300, "daily_limit": 5, "max_zip_mb": 50,
 "auto_approve": true}
```

### POST /builds

```bash
curl -s https://<API_DOMAIN>/v1/builds \
  -H "Authorization: Bearer $KATSU_TOKEN" -H 'Content-Type: application/json' \
  -d '{"prompt":"Buatkan website company profile 3 halaman untuk jasa konsultasi IT","kind":"website"}'
```

`kind`: `auto` (inferred), `website`, `video`, `script`. Returns `201` with the
build (`status: queued`). Limits: `BUILD_DAILY_LIMIT` builds per user per 24 h
(`429`), `503` when the builder or sandbox is disabled.

### GET /builds/{id}

```json
{
  "id": "…", "title": "Buatkan website company profile…", "status": "ready",
  "planner": "template", "zip_bytes": 1746, "file_count": 3,
  "download_url": "/v1/builds/<id>/download",
  "steps": [
    {"cmd":"mkdir -p site/assets","risk":"low","policy":"run","status":"ok","exit_code":0,
     "stdout":"","stderr":"","duration_ms":6,"reasons":["tidak ada pola berisiko"]},
    {"cmd":"python3 -m pip install --quiet --target vendor six","risk":"high","policy":"run",
     "status":"ok","exit_code":0}
  ]
}
```

Statuses: `queued` → `planning` → `running` → `ready` | `waiting_approval` |
`failed` | `cancelled`.

### GET /builds/{id}/download

The finished ZIP (`409` while the build is not ready, `404` if the file was
removed). Owner or admin only.

### POST /builds/{id}/approve  *(admin)*

Continues a build paused on a command that touches an unknown host or pipes a
remote script into a shell.

### POST /builds/{id}/cancel · DELETE /builds/{id}

Cancel stops the run (and wipes the workspace); delete also removes the stored
ZIP and the record. `204` on success.

### Telegram

```
/build buatkan website portfolio 3 halaman
/builds          # daftar build terakhir
```

The bot replies with progress, then sends the ZIP as a **document** (Telegram caps
documents at ~50 MB; larger results point to the dashboard).

### How a build runs

1. **Plan** — local model returns `{"title","commands"}`; on failure the built-in
   template for the detected kind is used, so a VPS without a model still works.
2. **Vet + run** each command via the sandbox runner (same blocklist as above).
   Safe commands and installs from `SANDBOX_ALLOW_HOSTS` run immediately;
   unknown hosts pause for approval; escapes fail the build.
3. **Deliver** — workspace archived to `/app/data/builds/<id>.zip`, listed with
   file count and size.

One build runs at a time per instance so chat stays responsive.

## Sandbox (build & ship a ZIP)

Admin-only. The AI builds projects (static sites, Python/Node packages, video
renders) inside a separate container and hands the workspace back as a ZIP.
Every command is vetted **before** it runs; blocked commands never reach the
runner. Event log: `audit_logs` actions `sandbox.*`.

### GET /sandbox/status

Runner health, tool inventory and active limits.

```json
{
  "enabled": true, "runner": "ok",
  "tools": {"python": "Python 3.12.8", "node": "v22.x", "npm": "10.x",
            "ffmpeg": "ffmpeg version 5.1", "git": "git version 2.39", "zip": "..."},
  "require_approval": true, "default_timeout": 120, "max_timeout": 600,
  "max_commands_per_day": 60,
  "allow_hosts": ["github.com", "pypi.org", "registry.npmjs.org", "..."]
}
```

### POST /sandbox/jobs

```bash
curl -s https://<API_DOMAIN>/v1/sandbox/jobs \
  -H "Authorization: Bearer $KATSU_ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"title":"Company profile","goal":"static site 3 halaman"}'
```

Returns the job (`id`, `title`, `goal`, `status`). With
`SANDBOX_REQUIRE_APPROVAL=true` the status is `pending`.

### POST /sandbox/jobs/{id}/approve

Marks the job `approved`. Required before **any** command runs while the gate is
enabled.

### POST /sandbox/jobs/{id}/exec

```bash
curl -s https://<API_DOMAIN>/v1/sandbox/jobs/<JOB_ID>/exec \
  -H "Authorization: Bearer $KATSU_ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"cmd":"mkdir -p site && printf \"<h1>Hi</h1>\" > site/index.html","timeout":60}'
```

```json
{"id":"…","exit_code":0,"stdout":"","stderr":"","duration_ms":14,
 "risk":"low","reasons":["tidak ada pola berisiko"],"truncated":false,
 "timeout_seconds":60}
```

Vetting rules:

| Level | Examples | Result |
| --- | --- | --- |
| `blocked` | `docker`, `mount`, `ssh`, `sudo`, `systemctl`, `/proc`, `/sys`, writes to `/etc`, `rm -rf /` | `400` — never runs |
| `high` | `pip install`, `npm install`, `apt install`, `git clone`, `curl`/`wget`, `curl … \| bash`, host outside `SANDBOX_ALLOW_HOSTS` | needs an `approved` job, otherwise `409` |
| `medium` | `ffmpeg`, `npx`/`vite`, `zip`/`tar` | runs (needs approval while the gate is on) |
| `low` | everything else | runs |

Other limits: `timeout` 1–600 s (default `SANDBOX_DEFAULT_TIMEOUT`), 200 KB
captured output per command, 25 MB uploads, `SANDBOX_MAX_COMMANDS_PER_DAY`
commands per admin per rolling 24 h (`429` past that), runner concurrency 2
(`409` "sandbox sibuk" when saturated).

### GET /sandbox/jobs/{id}/files

`{"job":"…","count":2,"files":[{"path":"site/index.html","bytes":14}]}`

### GET /sandbox/jobs/{id}/archive

Returns `application/zip` with the whole workspace (symlinks skipped, 500 MB
uncompressed cap → `413`, empty workspace → `404`). This is the deliverable:
download it, unzip, and the site/script/video is there.

### DELETE /sandbox/jobs/{id}

Wipes the workspace in the container and deletes the job plus its command log
(`204`). Files that were never downloaded are gone.

### Isolation notes

The runner container has **no** access to the host filesystem, the Docker
socket, the database or the application secrets — it receives only
`SANDBOX_TOKEN` and a private volume mounted at `/workspace`. It does have
outbound internet (needed to install packages), so vet what you install. See
[SECURITY.md](SECURITY.md#10-sandbox-ai-buildexecute-runner).

## Health

### GET /health (no `/v1`, no auth)

```json
{
  "status": "ok",
  "version": "1.3.0",
  "uptime_seconds": 3821,
  "database": "ok",
  "ollama": "ok",
  "disk_free_gb": 24.6,
  "disk_total_gb": 38.1
}
```

`GET /healthz` is the container liveness probe (plain `{"status":"ok"}`).

---

## Errors & limits

| Code | Meaning |
| --- | --- |
| 400 | Validation error (bad file type, SSRF-blocked URL, missing field) |
| 401 | Missing/invalid token |
| 403 | Insufficient role, disabled account, bad webhook secret |
| 404 | Resource not found or not owned by caller |
| 413 | Upload larger than `MAX_UPLOAD_MB` |
| 422 | Unprocessable content (e.g. unreadable PDF) |
| 429 | Daily/monthly quota exceeded, or rate limit hit |
| 502 | All inference backends failed |

Rate limiting: `RATE_LIMIT_PER_MINUTE` (default 120) per client IP via slowapi.
Quotas are per API key; a rejected request never silently spends beyond the
limit — it returns `429` and records no usage.

### Client example (Python)

```python
import httpx

with httpx.stream(
    "POST",
    "https://ai-api.example.com/v1/chat/completions",
    headers={"Authorization": f"Bearer {API_KEY}"},
    json={"model": "auto", "stream": True,
          "messages": [{"role": "user", "content": "hi"}]},
    timeout=120,
) as r:
    for line in r.iter_lines():
        if line.startswith("data: "):
            print(line[6:])
```
