# Katsu AI — API guide for AI agents

This document exists because an AI assistant cannot hold your API key and often
cannot make the call itself. Read this, then **generate code** that runs where the
key lives. Never paste a key into a chat window.

Three machine-readable companions ship with the deployment:

| Artefact | What it is | Use it for |
| --- | --- | --- |
| `GET /llms.txt` | text guide generated from the live schema | quick orientation, no tooling |
| `GET /openapi.json` | OpenAPI 3.1 schema (with `HTTPBearer` security) | generating clients, typed models |
| `GET /v1/meta` | capabilities + endpoint index as JSON | feature discovery at runtime |

Interactive docs: `/docs` → click **Authorize** → paste `sk-katsu-…` → *Try it out*.
That button exists only because the bearer scheme is declared in the schema
(`backend/app/main.py::custom_openapi`); without it the docs were read-only.

---

## 1. Authentication

Every `/v1/*` request except the three public ones (`/v1/auth/login`,
`/v1/meta`, the webhooks) needs:

```
Authorization: Bearer <token>
```

Accepted tokens:

* **API key** — `sk-katsu-…`. Create in Dashboard → *API keys* → **Create**.
  Per-key quotas, expiry and provider allow-lists are supported. This is the only
  sane choice for bots and scripts.
* **JWT** — `POST /v1/auth/login` → `access_token`; expires after
  `JWT_EXPIRE_MINUTES` (default 1440). Used by the web UI.

Key handling rules an agent must follow:

1. Read the key from the environment (`KATSU_API_KEY`), never from user messages.
2. If the user pasted a key in chat, tell them to rotate it.
3. On `401`, stop retrying — the key is wrong, expired or revoked.

---

## 2. First five calls

```bash
export KATSU_API_BASE=https://ai.example.com/v1
export KATSU_API_KEY=sk-katsu-xxx

# 1) what can this deployment do? (no auth)
curl -s "$KATSU_API_BASE/meta" | jq '{version, capabilities}'

# 2) which models exist?
curl -s "$KATSU_API_BASE/models" -H "Authorization: Bearer $KATSU_API_KEY" | jq '.data[].id'

# 3) chat (OpenAI-compatible body)
curl -s "$KATSU_API_BASE/chat/completions" \
  -H "Authorization: Bearer $KATSU_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"auto","messages":[{"role":"user","content":"halo, siapa kamu?"}]}' | jq -r '.choices[0].message.content'

# 4) ask the agent to build something (returns immediately)
BUILD=$(curl -s "$KATSU_API_BASE/builds" \
  -H "Authorization: Bearer $KATSU_API_KEY" -H 'Content-Type: application/json' \
  -d '{"prompt":"buatkan website company profile 3 halaman, dark mode","kind":"website"}' | jq -r .id)

# 5) poll, then download the ZIP (binary!)
curl -s "$KATSU_API_BASE/builds/$BUILD" -H "Authorization: Bearer $KATSU_API_KEY" | jq '{status, file_count, error}'
curl -s -o site.zip "$KATSU_API_BASE/builds/$BUILD/download" -H "Authorization: Bearer $KATSU_API_KEY"
unzip -l site.zip
```

Python equivalent (no dependencies) is in `scripts/katsu_client.py`; the
Telegram bot in `integrations/telegram/bot_ai.py` uses the same shapes.

---

## 3. Response shapes

### 3.1 Chat

Request:

```json
{
  "model": "auto",
  "messages": [
    {"role": "system", "content": "jawab singkat"},
    {"role": "user", "content": "ringkas: ..."}
  ],
  "skill": "customer-support",
  "stream": false
}
```

Response `200`:

```json
{
  "id": "chatcmpl-7f2a…",
  "object": "chat.completion",
  "created": 1763380000,
  "model": "qwen2.5:1.5b",
  "provider": "ollama",
  "choices": [
    {"index": 0, "message": {"role": "assistant", "content": "…"}, "finish_reason": "stop"}
  ],
  "usage": {"prompt_tokens": 22, "completion_tokens": 61, "total_tokens": 83}
}
```

Multi-modal content (vision) uses OpenAI parts; only base64 `data:` URLs are
accepted (remote URLs are refused to block SSRF):

```json
{"role": "user", "content": [
  {"type": "text", "text": "apa isi gambar ini?"},
  {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,…"}}
]}
```

Streaming (`"stream": true`) answers with `text/event-stream`:

```
data: {"id":"…","choices":[{"delta":{"content":"Ha"},"index":0}]}
data: {"id":"…","choices":[{"delta":{"content":"lo"},"index":0}]}
data: [DONE]
```

Parse only `choices[0].delta.content`; ignore other keys.

### 3.2 Builds

`POST /v1/builds` → `201`:

```json
{
  "id": "c221b947-d04a-4a10-b954-fa3637898968",
  "title": "",
  "prompt": "buatkan website company profile 3 halaman, dark mode",
  "kind": "website",
  "status": "queued",
  "error": "",
  "planner": "",
  "zip_name": "",
  "zip_bytes": 0,
  "file_count": 0,
  "created_at": "2026-11-17T08:31:02.114231",
  "finished_at": null,
  "download_url": "",
  "steps": []
}
```

`GET /v1/builds/{id}` while running:

```json
{
  "id": "c221b947-…",
  "title": "Buatkan website company profile…",
  "status": "running",
  "planner": "template",
  "steps": [
    {"cmd": "mkdir -p site/assets", "risk": "low", "policy": "run", "status": "ok", "exit_code": 0,
     "stdout": "", "stderr": "", "duration_ms": 6, "reasons": ["tidak ada pola berisiko"]},
    {"cmd": "python3 -m pip install --quiet --target vendor six", "risk": "high", "policy": "run",
     "status": "running", "exit_code": null, "stdout": "", "stderr": "", "duration_ms": 0,
     "reasons": ["instal paket Python dari jaringan"]}
  ]
}
```

`GET /v1/builds/{id}/download` → `200`, `content-type: application/zip`, raw bytes.

`kind` must be one of `auto`, `website`, `video`, `script` — anything else is a
`422` with `type: string_pattern_mismatch`. Send `auto` unless you know better;
the planner picks the template.

Status machine:

```
queued → planning → running → ready
                        ├──→ waiting_approval → (admin approves) → running …
                        └──→ failed | cancelled
```

* `waiting_approval` — a command touched an unknown host or piped a remote script
  into a shell. A **human admin** must approve it in Dashboard → AI builder.
  Polling will never resolve this by itself: tell the user.
* `failed` — `error` holds the reason (`perintah diblokir: …`, `command gagal
  (exit 1): …`, quota/timeout). Fix the request rather than retry blindly.
* Builds interrupted by a backend restart become `failed` with
  "terputus karena backend restart" — re-create the build.

### 3.3 Sandbox console (admin)

`POST /v1/sandbox/jobs` → approve → `POST /v1/sandbox/jobs/{id}/exec`
`{"cmd": "...", "timeout": 60}`:

```json
{"id": "…", "exit_code": 0, "stdout": "…", "stderr": "", "duration_ms": 14,
 "risk": "low", "reasons": ["tidak ada pola berisiko"], "truncated": false, "timeout_seconds": 60}
```

Blocked commands return `400` with
`{"detail": {"message": "perintah diblokir", "reasons": ["…"]}}`.

### 3.4 Meta and the docs themselves

`GET /v1/meta` (no auth) — use it to discover the deployment before calling it:

```json
{
  "name": "Katsu AI",
  "version": "1.3.0",
  "api_prefix": "/v1",
  "auth": {"type": "bearer", "header": "Authorization",
           "schemes": ["api_key (sk-katsu-...)", "jwt (POST /v1/auth/login)"]},
  "capabilities": ["chat (OpenAI-compatible, streaming)", "vision (base64 image parts)",
                   "skills (named system prompts)", "memory (per-user facts)",
                   "knowledge base / RAG (pdf, docx, txt, md, html, zip)",
                   "ai builder (prompt -> project -> ZIP, delivered by API or Telegram)",
                   "sandbox console (admin: run vetted commands, download workspace)"],
  "docs": {"openapi": "/openapi.json", "swagger": "/docs", "llms_txt": "/llms.txt"},
  "limits": {
    "Chat": "`RATE_LIMIT_PER_MINUTE` (default 120/min per key), `OLLAMA_MAX_CONCURRENT` local slots.",
    "Images": "base64 `data:` URLs only (remote URLs refused), 10 MB each, needs `qwen2.5vl:3b`.",
    "Uploads": "`MAX_UPLOAD_MB` (25) per file; archives expand to 50 files / 100 MB.",
    "Builds": "`BUILD_DAILY_LIMIT` (5 per user / 24 h), `BUILD_MAX_STEPS` (12), `BUILD_STEP_TIMEOUT` (300 s), `BUILD_MAX_ZIP_MB` (50).",
    "Sandbox console": "`SANDBOX_MAX_COMMANDS_PER_DAY` (60/admin), 200 KB captured output, 25 MB uploads."
  },
  "endpoints": [{"method": "POST", "path": "/v1/chat/completions", "auth": true, "summary": "..."}],
  "base_url": "https://ai.example.com"
}
```

`GET /llms.txt` is the same information as prose. `GET /openapi.json` is the
authoritative schema; every protected operation carries
`"security": [{"HTTPBearer": []}]`.

### 3.5 Everything else

`/v1/memory`, `/v1/skills`, `/v1/knowledge/*`, `/v1/usage`, `/v1/admin/*` follow
the usual CRUD shapes; the OpenAPI schema is authoritative for fields.

---

## 4. Errors

| Code | Meaning | What an agent should do |
| --- | --- | --- |
| 400 | Bad request / blocked command / bad upload | fix the payload, do not retry unchanged |
| 401 | Missing, invalid or expired credential | stop; ask the operator to create/rotate a key |
| 403 | Authenticated but not allowed | needs admin role or the owner's key |
| 404 | Unknown id / deleted ZIP / empty workspace | re-list, then recreate |
| 409 | Build not ready, awaiting approval, sandbox busy | back off and retry; approval is human |
| 413 | Upload/archive too large | shrink input |
| 422 | Validation error | read `detail[].loc` and fix exactly those fields |
| 429 | Rate limit or quota | exponential backoff; quotas are rolling 24 h |
| 500 | Unhandled server error | retry once, then report with the request id |
| 502 | No inference backend / sandbox unreachable | retry once; check `/health` |
| 503 | Feature disabled (builder/sandbox) | ask the operator; no retry loop |

Validation errors:

```json
{"detail": [{"loc": ["body", "messages"], "msg": "Field required", "type": "missing"}]}
```

---

## 5. Limits (defaults, all configurable)

| Area | Limit |
| --- | --- |
| Requests | `RATE_LIMIT_PER_MINUTE` = 120/min per credential |
| Local inference | `OLLAMA_MAX_CONCURRENT` = 2 concurrent requests |
| Images | base64 only, `VISION_MAX_IMAGE_MB` = 10 MB, needs `qwen2.5vl:3b` |
| Uploads | `MAX_UPLOAD_MB` = 25; archives expand to 50 files / 100 MB |
| Builds | 5 per user / 24 h (`BUILD_DAILY_LIMIT`), 12 commands, 300 s/command, ZIP ≤ 50 MB |
| Sandbox console | 60 commands/admin/day, 200 KB captured output, 25 MB uploads |

`GET /v1/builds/status` and `GET /v1/sandbox/status` report the effective values
at runtime — read them instead of hard-coding.

---

## 6. Reference client pattern (Python)

```python
import json, os, time, urllib.request

BASE = os.environ["KATSU_API_BASE"].rstrip("/")
KEY = os.environ["KATSU_API_KEY"]

def call(method, path, payload=None, raw=False):
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        BASE + path, method=method, data=body,
        headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = resp.read()
    return data if raw else json.loads(data or b"{}")

build = call("POST", "/builds", {"prompt": "buatkan website katalog produk"})
while True:
    build = call("GET", f"/builds/{build['id']}")
    if build["status"] in {"ready", "failed", "cancelled", "waiting_approval"}:
        break
    time.sleep(3)
if build["status"] == "ready":
    open("hasil.zip", "wb").write(call("GET", f"/builds/{build['id']}/download", raw=True))
```

`scripts/katsu_client.py` is the same idea with typed helpers, `--check`-able
from the CLI.

---

## 7. Telegram bot recipe (the "AI cannot call the API" case)

An LLM in a chat cannot execute HTTP with your secret. The deployable shape is:

```
Telegram ⇄ bot_ai.py (holds KATSU_API_KEY) ⇄ Katsu API ⇄ sandbox (builds)
```

* `integrations/telegram/bot_ai.py` — dependency-free long-polling bot:
  `/start`, `/help`, `/chat`, `/build`, `/builds`, `/status`; downloads the ZIP
  and sends it with `sendDocument`; explains `waiting_approval` instead of hanging.
* `integrations/telegram/set_webhook.py` — server-side webhook mode (the bot runs
  inside Katsu; the API key never leaves the VPS).
* Setup: `export TELEGRAM_BOT_TOKEN=… KATSU_API_BASE=… KATSU_API_KEY=…` then
  `python3 integrations/telegram/bot_ai.py --check` before starting it.

If you want an agent platform (Claude/ChatGPT/Gemini) to call Katsu directly, it
needs a connector it is allowed to use (custom GPT action, MCP server, function
calling). Until such a connector exists, the correct pattern is: the agent writes
code, you run it where the key lives.

---

## 8. Practical notes

* `model: "auto"` uses the hybrid router (local for simple prompts, external when
  configured). Pin a model only when you need determinism.
* Local generation on a 4 vCPU box is single-slot: prefer streaming for long
  answers; front the API with a queue if you fan out.
* Everything is tenant-scoped: a key sees only its own user's memory, skills and
  builds. Admin keys see everything.
* Downloads are ZIPs — verify with `zipfile.is_zipfile()` rather than parsing text.
* Log `build["id"]` with any failure report; it is the fastest way to find the
  command log (`GET /v1/builds/{id}`) and the audit trail.
