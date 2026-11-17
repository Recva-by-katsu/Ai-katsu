"""Machine-readable documentation for AI agents (and the humans who build them).

Two artefacts, one source:

* ``GET /llms.txt`` — the convention LLM crawlers look for: a compact text guide
  with auth, endpoints, request/response shapes, error codes and limits.
* ``GET /v1/meta`` — the same facts as JSON, for an agent that prefers parsing.

The endpoint list is generated from the live OpenAPI schema, so it cannot drift
from the code. Everything below the generated section is hand-written prose that
answers the questions an agent actually asks: which credential, which shape,
what breaks, and how to recover.
"""
from __future__ import annotations

from fastapi import FastAPI

# Paths that never need a bearer token.
PUBLIC_PATHS = {
    "/",
    "/health",
    "/healthz",
    "/llms.txt",
    "/v1/meta",
    "/v1/auth/login",
    "/v1/telegram/webhook",
    "/v1/whatsapp/webhook",
    "/openapi.json",
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
}

# Endpoints an agent most likely needs first, in the order they should be read.
CORE_FLOW = [
    ("POST", "/v1/auth/login", "Exchange email+password for a JWT (humans in the UI)."),
    ("GET", "/v1/models", "List models; `auto` routes automatically, `ollama-*` are local."),
    ("POST", "/v1/chat/completions", "OpenAI-compatible chat, streaming or whole answer."),
    ("POST", "/v1/builds", "Ask the agent to build a project; returns a build id."),
    ("GET", "/v1/builds/{build_id}", "Poll status + per-command log."),
    ("GET", "/v1/builds/{build_id}/download", "Download the finished ZIP (binary)."),
    ("POST", "/v1/skills", "Reusable system prompts (behaviour presets)."),
    ("POST", "/v1/memory", "Persistent facts/preferences per user."),
    ("POST", "/v1/knowledge/upload", "Add documents (pdf/docx/txt/md/html/zip) to RAG."),
]

ERRORS = [
    ("400", "Bad request", "Malformed JSON, blocked command, invalid upload.", "Fix the payload; do not retry unchanged."),
    ("401", "Unauthenticated", "Missing/expired key or JWT.", "Refresh the key from the dashboard; never hard-code it."),
    ("403", "Forbidden", "Authenticated but not allowed (admin-only, other user's build).", "Use an admin token or the owner's key."),
    ("404", "Not found", "Unknown id, empty workspace, deleted ZIP.", "Re-read the resource list; a deleted build is gone."),
    ("409", "Conflict", "Build not ready yet, or waiting for approval / sandbox busy.", "Poll again with backoff; approval is a human step."),
    ("413", "Payload too large", "Upload or archive over the cap.", "Shrink the file; see limits below."),
    ("422", "Validation error", "Pydantic rejected the body (fields listed in `detail`).", "Read `detail[].loc` and fix exactly those fields."),
    ("429", "Rate limited / quota", "Per-minute limit or daily build/quota exhausted.", "Back off; quotas reset on a rolling 24 h window."),
    ("502", "Upstream failure", "No inference backend, sandbox unreachable.", "Retry once, then surface it; check /health."),
    ("503", "Disabled", "Sandbox/builder switched off or `SANDBOX_TOKEN` missing.", "Ask the operator; do not retry in a loop."),
]

LIMITS = [
    ("Chat", "`RATE_LIMIT_PER_MINUTE` (default 120/min per key), `OLLAMA_MAX_CONCURRENT` local slots."),
    ("Images", "base64 `data:` URLs only (remote URLs refused), 10 MB each, needs `qwen2.5vl:3b`."),
    ("Uploads", "`MAX_UPLOAD_MB` (25) per file; archives expand to 50 files / 100 MB."),
    ("Builds", "`BUILD_DAILY_LIMIT` (5 per user / 24 h), `BUILD_MAX_STEPS` (12 commands), "
               "`BUILD_STEP_TIMEOUT` (300 s), `BUILD_MAX_ZIP_MB` (50)."),
    ("Sandbox console", "`SANDBOX_MAX_COMMANDS_PER_DAY` (60/admin), 200 KB captured output, 25 MB uploads."),
]


def _endpoint_line(method: str, path: str, summary: str, public: bool) -> str:
    auth = "auth: none" if public else "auth: bearer"
    return f"{method.upper():6} {path:32} {auth:12} {summary or '-'}"


def build_llms_txt(app: FastAPI, base_url: str = "") -> str:
    """Render /llms.txt from the live schema + the prose above."""
    schema = app.openapi()
    paths = schema.get("paths", {})

    listed: list[str] = []
    for path in sorted(paths):
        public = path in PUBLIC_PATHS
        for method, operation in sorted(paths[path].items()):
            if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue
            listed.append(_endpoint_line(method, path, operation.get("summary", ""), public))

    core = "\n".join(
        f"{i}. {method} {path} — {why}" for i, (method, path, why) in enumerate(CORE_FLOW, start=1)
    )
    errors = "\n".join(f"| {code} | {name} | {cause} | {fix} |" for code, name, cause, fix in ERRORS)
    limits = "\n".join(f"- {area}: {rule}" for area, rule in LIMITS)

    return f"""# Katsu AI — API guide for AI agents

Base URL: {base_url or "<your deployment, e.g. https://ai.example.com>"}
Machine schema: /openapi.json   Interactive: /docs (click Authorize, paste the key)
Capabilities JSON: /v1/meta     Human guide: docs/AGENT_API.md

## Authentication

Every `/v1/*` call except `/v1/auth/login`, `/v1/meta` and the webhooks needs:

    Authorization: Bearer <token>

Two token kinds are accepted:

1. **API key** — `sk-katsu-...`, created in the dashboard (API keys → Create).
   This is what bots and scripts must use. It can carry per-key quotas,
   provider allow-lists and an expiry.
2. **JWT** — returned by `POST /v1/auth/login`; used by the web UI, expires in
   `JWT_EXPIRE_MINUTES`.

Rules for an AI agent:

- **Never ask for, print, or store a key inside a prompt.** Write code that reads
  `KATSU_API_KEY` from the environment and run that code where the key lives.
- If you cannot execute the request yourself (no network, no secret), generate the
  code/config for the user instead of asking them to paste the key into chat.
- On `401`, stop and tell the user to create/rotate the key — do not loop.

## First five calls

{core}

## Every endpoint

```text
{chr(10).join(listed)}
```

## Request/response shapes

- Chat: OpenAI-compatible. Non-stream returns
  `{{"id","object":"chat.completion","created","model","provider","choices":[{{"index","message":{{"role","content"}},"finish_reason"}}],"usage":{{"prompt_tokens","completion_tokens","total_tokens"}}}}`.
  Streaming uses SSE (`data: {{...}}` chunks, terminated by `data: [DONE]`).
- Chat message content may be a string or a list of parts
  (`{{"type":"text","text":...}}`, `{{"type":"image_url","image_url":{{"url":"data:image/jpeg;base64,..."}}}}`).
- Builds: `{{"id","title","prompt","kind","status","error","planner","steps":[...],
  "file_count","zip_bytes","download_url"}}`; `status` is one of
  `queued|planning|running|waiting_approval|ready|failed|cancelled`.
  `steps[].status` is `pending|running|ok|failed|blocked|review` with
  `cmd`, `risk`, `exit_code`, `stdout`, `stderr`, `reasons`.
- Downloads (`/v1/builds/{{id}}/download`) return `application/zip` bytes; write
  them to a file, do not try to JSON-parse them.
- Errors are always `{{"detail": "<message>"}}` or, for validation,
  `{{"detail": [{{"loc":[...],"msg":...,"type":...}}]}}`. `builds`/`sandbox`
  conflicts may return a structured `detail` object with `message` and `reasons`.

## Errors and what to do

| Code | Name | Cause | Action |
|---|---|---|---|
{errors}

## Limits

{limits}

## Building a Telegram bot on top of this API

The recommended shape (works from any language, no key inside the AI chat):

1. Create an API key in the dashboard.
2. Put it in the bot host's environment as `KATSU_API_KEY`, together with
   `TELEGRAM_BOT_TOKEN`.
3. The bot calls `POST /v1/chat/completions` for chat and `POST /v1/builds` for
   "buatkan ..."; it polls `GET /v1/builds/{{id}}` until `ready`, then downloads
   the ZIP and sends it with `sendDocument`.
4. `waiting_approval` means a human admin must approve the risky step in
   Dashboard → AI builder. Tell the user instead of retrying.

A working, dependency-free implementation lives in
`integrations/telegram/bot_ai.py` (long polling, `/chat`, `/build`, `/builds`,
`/help`). Katsu also has a server-side webhook mode:
`integrations/telegram/set_webhook.py` + Dashboard → Telegram bot.

## Notes that save time

- `model: "auto"` lets the router choose local vs external; pin a model only when
  you need a specific one.
- Local generation is single-slot on a 4 vCPU box: expect seconds, not
  milliseconds, and prefer streaming for long answers.
- Builds are serialised (one at a time) and survive as `failed` after a restart —
  ask the user to re-run instead of waiting forever.
- Everything is tenant-scoped: a key sees its own user's memory, skills and builds.
"""


def build_meta(app: FastAPI, version: str) -> dict:
    schema = app.openapi()
    endpoints = []
    for path, operations in sorted(schema.get("paths", {}).items()):
        for method, operation in sorted(operations.items()):
            if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue
            endpoints.append({
                "method": method.upper(),
                "path": path,
                "summary": operation.get("summary", ""),
                "auth": path not in PUBLIC_PATHS,
            })
    return {
        "name": "Katsu AI",
        "version": version,
        "api_prefix": "/v1",
        "auth": {
            "type": "bearer",
            "header": "Authorization",
            "schemes": ["api_key (sk-katsu-...)", "jwt (POST /v1/auth/login)"],
        },
        "capabilities": [
            "chat (OpenAI-compatible, streaming)",
            "vision (base64 image parts)",
            "skills (named system prompts)",
            "memory (per-user facts)",
            "knowledge base / RAG (pdf, docx, txt, md, html, zip)",
            "ai builder (prompt -> project -> ZIP, delivered by API or Telegram)",
            "sandbox console (admin: run vetted commands, download workspace)",
        ],
        "docs": {
            "openapi": "/openapi.json",
            "swagger": "/docs",
            "llms_txt": "/llms.txt",
        },
        "limits": {area: rule for area, rule in LIMITS},
        "endpoints": endpoints,
    }
