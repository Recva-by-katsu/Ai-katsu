# Architecture

## 1. Components

| Service | Image / build | Responsibility | Resources |
| --- | --- | --- | --- |
| `caddy` | `caddy:2-alpine` | TLS termination, routing, security headers | minimal |
| `backend` | `backend/Dockerfile` (FastAPI + uvicorn) | API, router, RAG, memory, auth, admin | 2 CPU / 2 GB |
| `dashboard` | `dashboard/Dockerfile` (Vite build → nginx) | Admin SPA + `/v1` proxy | 0.5 CPU / 256 MB |
| `db` | `pgvector/pgvector:pg16` | Relational data + embeddings storage | 1 CPU / 1 GB |
| `redis` | `redis:7-alpine` | Cache/queue substrate, LRU 256 MB | small |
| `ollama` | `ollama/ollama` | CPU inference, one resident model | 2 CPU / 3 GB |
| `research-worker` | backend image, different command | Autonomous learning loop | 0.5 CPU / 512 MB |

Only Caddy publishes host ports (80/443). Everything else is on the internal
network.

## 2. Backend layout

```
backend/app/
├── main.py            FastAPI assembly, lifespan (init_db, admin seed, source seed)
├── config.py          pydantic-settings (env + .env)
├── database.py        engine/session, SQLite (NullPool) vs Postgres (pooled)
├── models.py          SQLAlchemy 2.0 ORM (14 tables)
├── schemas.py         request/response models
├── security.py        bcrypt, API keys, JWT, secret encryption
├── deps.py            bearer auth, roles, quotas, audit
├── routers/           auth, chat, memory, knowledge, admin, telegram, whatsapp, health
├── services/
│   ├── providers.py   Ollama + OpenAI-compatible adapters (retry/timeout/usage)
│   ├── router.py      hybrid routing, fallback, concurrency, cost recording
│   ├── embeddings.py  deterministic 384-dim hash embeddings + cosine
│   ├── rag.py         extraction, chunking, indexing, tenant-scoped search
│   ├── research.py    SSRF guard, sanitising, fetch/parse, pipeline
│   └── runtime.py     DB settings override > .env (masked reads)
└── workers/research_worker.py   periodic loop
```

## 3. Data model

| Table | Purpose |
| --- | --- |
| `users` | accounts, bcrypt hash, role, active flag |
| `api_keys` | hashed keys, prefix, quotas, expiry, provider allow-list |
| `providers` | external OpenAI-compatible endpoints, encrypted keys, priority, costs |
| `usage_records` | per-request tokens/cost/model/provider/endpoint |
| `memories` | per-user kind/content/embedding/expiry |
| `documents` | knowledge metadata: source, domain, collection, trust, approval, fingerprint |
| `chunks` | chunk text + 384-dim vector + document link |
| `research_sources` | allow-listed feeds/docs with trust level |
| `research_runs` | run status, sources checked, documents added |
| `datasets`, `training_jobs` | fine-tuning workflow + LoRA/QLoRA configs |
| `telegram_links`, `whatsapp_links` | chat id → KATSU user, opt-in state |
| `sandbox_jobs`, `sandbox_commands` | workspace per admin + every executed command with risk/exit code/output |
| `builds` | one row per AI build: prompt, kind, plan, per-step log, status, ZIP metadata |
| `audit_logs` | actor, action, detail, IP |
| `settings` | dashboard-managed overrides (masked on read) |

Vectors are stored as JSON-serialised float arrays and compared in Python.
That keeps the schema portable between SQLite (dev/test) and Postgres while the
`pgvector` extension is enabled and available for a future native column. At the
expected corpus size for a single VPS (tens of thousands of chunks) this is fast
and avoids a second embedding model service.

## 4. Inference & routing

```
request ─► auth ─► quota ─► RAG/memory injection ─► router
                                                  ├─ local (Ollama, semaphore=2)
                                                  └─ external providers (priority, retry)
                                                        └─ fallback on error/timeout
        ◄─ response + usage/cost record + audit
```

* Complexity heuristic: keyword scan for reasoning/coding/math terms →
  external when `ROUTER_DEFAULT=hybrid`.
* Explicit `model` prefers a provider that lists it, otherwise the local model.
* `allowed_providers` from the API key filters the candidate set.
* Streaming always flushes tokens; usage for streaming is recorded by the
  adapter when the provider returns usage.

## 5. RAG pipeline

1. Extract text (pypdf, python-docx, charset-normalised text, BeautifulSoup for HTML).
2. Fingerprint (SHA-256 of normalised text) → duplicate suppression per owner.
3. Chunk (≈1000 chars, 200 overlap) and embed with the local hash embedder.
4. Store document + chunks with collection, trust level, global/approval flags.
5. Search: cosine similarity over chunks the caller may access, top-k, optional
   collection filter; results include title, URL, score and chunk text.
6. Chat with `use_rag` prepends retrieved context as a system message and returns
   `citations` in the response.

Hash embeddings are deterministic and dependency-free: they give stable lexical
similarity without downloading a transformer, which matters on a CPU-only VPS
where local generation already uses the available cores. Retrieval quality is
lexical-semantic rather than deep-semantic; swapping in a real embedding model
is a one-file change (`services/embeddings.py`).

## 6. Research pipeline

```
sources (RSS/docs/website)
   └─ SSRF validate → fetch (20 s, 2 MB, 3 redirects) → sanitise
        → extract text → fingerprint dedupe → summarise (local)
        → embed → store document/chunks (approval-gated)
        → record run metrics
```

Runs happen in the `research-worker` container at
`RESEARCH_INTERVAL_HOURS`, capped at `research_max_pages_per_run`, with sleeps
between fetches. The worker never mutates model weights or system prompts.

## 7. Dashboard

React 18 + Vite, single-page, dark theme, responsive. JWT in `localStorage`,
`fetch` wrapper injects the bearer token; nginx proxies `/v1` to the backend so
the browser only talks to its own origin (no CORS or localhost assumptions).
Every page performs real API calls — there are no mock controls.

## 7a. Builder sandbox (v1.1.0)

```
dashboard ──POST /v1/sandbox/jobs/{id}/exec──► backend
                                                │ 1. assess_command()  → blocked / high / medium / low
                                                │ 2. approval gate + daily quota + audit
                                                ▼
                                     sandbox runner (own container)
                                       │ token auth, deny-list, timeout, semaphore
                                       ▼
                                     /workspace/<job_id>  ──► GET .../archive → ZIP
```

* One container, one volume, no shared database or host mount. It exists so the
  AI can build real artifacts (site, script, rendered video) and ship them as a
  ZIP instead of only describing them.
* Vetting is duplicated on purpose: backend classification is the policy the
  operator sees (and can be reviewed in logs), the runner's deny list is the
  last line before `subprocess`.
* Build artefacts stay on the sandbox volume until downloaded or deleted;
  `SANDBOX_MAX_ARCHIVE_MB` (500 MB) bounds the download.

## 7b. AI builder (v1.2.0)

```
user (dashboard / Telegram)
   │ POST /v1/builds  "buatkan website company profile"
   ▼
builder service ── plan ──► local model (JSON)  ──fallback──► template
   │                            │
   │  for each command:         ▼
   │   decide()  ──► run   ──► sandbox runner ──► /workspace/<build>
   │             ├─► review (pause, admin approves)
   │             └─► block  (fail with reason)
   ▼
archive ──► $KATSU_DATA_DIR/builds/<id>.zip ──► dashboard download / Telegram document
```

* Builds are serialised (`asyncio.Semaphore(1)`) so a 4 vCPU box keeps answering
  chat while a project is generated; the sandbox runner limits concurrency too.
* The plan is data, not code: commands are vetted individually, so a bad model
  answer can never do more than a single reviewed command could.
* `flag_modified` is required when mutating the JSON columns (`steps`, `plan`,
  `approved_steps`) — otherwise SQLAlchemy skips the UPDATE.
* Restart recovery marks `queued`/`planning`/`running` builds as failed: the
  asyncio task driving a build does not survive a restart.

## 8. Why these choices for 4 vCPU / 8 GB / no GPU

* One small Q4 model (1.5B) keeps generation responsive while leaving RAM for
  Postgres and page cache.
* Hash embeddings avoid a second inference model.
* Research runs in a tiny separate container so it can be stopped or starved
  without affecting the API.
* Postgres + Redis are constrained with explicit CPU/memory limits and the cache
  uses an LRU policy.
* CPU-only: no CUDA base images, no GPU drivers, no model sharding.

## Skills (v1.0.5)

`skills` stores a named system prompt `(name, system_prompt, temperature, user_id, is_enabled)`.
`user_id` NULL marks a global skill. `POST /v1/chat/completions` resolves the
requested skill and prepends its prompt as a `system` message before RAG
context; Telegram/WhatsApp fall back to the skill named `default`.
