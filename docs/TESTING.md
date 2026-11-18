# Testing

This document records **what was actually executed** for this release, what was
not, and how to verify the rest on a real VPS. Nothing below is claimed as
passing unless it was run.

Build environment: Ubuntu container, Python 3.11, Node 22, **no Docker daemon,
no GPU, no UpCloud VPS, no Telegram/WhatsApp/provider credentials.**

---

## 1. Executed and passing

### 1.1 Backend test suite

```bash
cd backend
python3 -m pytest tests/ -q
# 109 passed, 7 skipped (the 7 end-to-end tests are opt-in: KATSU_SANDBOX_E2E=1)
```

Coverage (SQLite-backed TestClient, isolated DB per run):

| Area | Tests |
| --- | --- |
| Health & root | `/health`, `/healthz`, `/` returns HTML (not a file), `/v1` + `/v1/` redirect to `/docs`, `/health` version matches `app/version.py` |
| Auth | login success, login failure, unauthorized `401`, admin seeding |
| Models | OpenAI-compatible `/v1/models` incl. `auto` |
| Chat | request validation (empty/invalid messages), provider-failure path
| Agent docs & clients | `test_agent_api.py` (13): `securitySchemes.HTTPBearer` + per-operation `security`, public paths
  unauthenticated (`/v1/meta`, `/v1/auth/login`), `/docs` served, `/llms.txt` content/host header, `/v1/meta` shape and
  `docs{}` links resolve, reference client request building (public call without key, `waiting_approval`), Telegram
  multipart body and chat payload |
| Builder | policy (auto-run / review / block), templates for website·video·script, plan parsing, background scheduling, lifecycle (queued→ready→ZIP→delete), approval pause+resume, blocked command fails build, quota 429, tenant isolation 403, cancel, download-before-ready 409, restart recovery |
| Telegram | `/build` without link, empty prompt, job creation + acknowledgement, `/builds` listing, document sender no-op without token |
| Sandbox console | non-admin gets `403` on `/v1/sandbox/*` |
| Sandbox | blocked commands (docker/ssh/mount/sudo/rm -rf //proc), high-risk network installs, empty + oversized commands, output clipping, auth `401`, status payload, full job lifecycle (create → pending `409` → approve → blocked `400` → exec → log → files → ZIP → delete), high-risk gate, empty-archive `404`, traversal job id |
| Embeddings | 384-dim vectors, list input |
| Memory | create, list, semantic search, delete, expiry handling |
| Knowledge | upload → chunk → search, unsupported type `400`, empty/oversized rejection, tenant access |
| RAG ranking | three documents, three queries — correct document ranked first |
| API keys | create (raw key returned once), list, revoke, rotate |
| Providers | admin CRUD, SSRF-blocked source `400`, encrypted key storage |
| Research | default curated sources seeded, run listing |
| Settings | secret masking, masked write does not overwrite |
| Migrations | `alembic upgrade head` on an empty database creates all 15 tables |
| Messaging | Telegram webhook `200`, WhatsApp verify `403`, opt-in creates pending link, link listing, `/admin/telegram/status` explains a missing token without calling Telegram |
| Backup | JSON export schema/headers |
| Skills | CRUD, duplicate-name `409`, empty prompt `400`, chat injects the skill system prompt + temperature override, unknown skill `404` |
| Vision | OpenAI `image_url` parts → Ollama `images` (raw base64), remote URLs refused, `auto` switches to the vision model, `/v1/models` exposes it |
| Archives | `.zip` upload indexes every supported member (2 documents, searchable), archives with no supported files → `422` |
| Rate limiting | forwarded client IP used as the limiter key (proxy-aware) |

### 1.2 Lint

```bash
ruff check backend/app --select E9,F63,F7,F82,F401   # All checks passed!
python -m compileall -q backend/app                  # OK
```

### 1.3 Dashboard production build

```bash
cd dashboard
npm ci --no-audit --no-fund
npm run build
# vite v6.4.6 — 47 modules transformed
# dist/index.html 0.41 kB · index.css 2.53 kB · index.js 200.78 kB (gzip 61.59 kB)
```

### 1.4 Shell scripts

```bash
for f in install.sh update.sh backup.sh restore.sh status.sh uninstall.sh installer/*.sh; do bash -n "$f"; done
# all OK; executable bits verified
```

### 1.5 Installer dry-run (stubbed system commands)

`install.sh` was executed end-to-end twice with `PATH`-stubbed `apt-get`, `dpkg`,
`ufw`, `ss`, `systemctl`, `docker`, `curl`, `openssl`, `id` and `hostname`, in a
throw-away copy of the repository (no real Docker/systemd touched):

| Check | Result |
| --- | --- |
| Fresh run (`--yes`, env overrides) | exit 0, `.env` written mode 600, correct keys/values |
| Re-run with existing `.env` | exit 0, `SECRET_KEY`, `POSTGRES_PASSWORD`, admin password **preserved**, existing `.initial-api-key` preserved |
| Missing log path | falls back to `/tmp/katsu-install.log` instead of aborting |
| Invalid backup retention | coerced to 7 days with a warning |
| `backup.sh` / `backup.sh --quiet` / `status.sh` / `status.sh --json` / `restore.sh --yes` | exit 0 with stubs, sensible warnings |
| API-key creation snippet | extracted from `install.sh`, run against a live uvicorn + SQLite instance → produced `sk-katsu-…` that authenticated successfully |

This caught real set -e/`unbound variable` bugs (see `CHANGELOG.md` 1.0.1). A real
fresh-VPS run is still required — stubs cannot prove apt/Docker/network behaviour.

### 1.6 Live API smoke (real uvicorn, SQLite)

Started `uvicorn app.main:app` with seeded admin and exercised the API over HTTP:

| Check | Result |
| --- | --- |
| `GET /health` | `200` `{"status":"ok","database":"ok","ollama":"unavailable",...}` |
| `POST /v1/auth/login` | `200`, JWT issued (193 chars) |
| `GET /v1/models` | `200`, lists local default + `auto` |
| `POST /v1/memory` → `GET /v1/memory?q=` | entry created and retrieved |
| `POST /v1/embeddings` | `200`, 384 dims, unit norm |
| `POST /v1/knowledge/upload` ×3 | `200`, 1 chunk each |
| `GET /v1/knowledge/search` ×3 | correct document ranked first (scores 0.279 / 0.239 / 0.338 vs ≈0.05–0.08 for the others) |
| `POST /v1/chat/completions` | `502` with explicit message `No inference backend available…` — expected without Ollama, confirms graceful degradation rather than a hang |
| `GET /healthz`, `/docs`, `/openapi.json` | `200` |

This proves the API surface, auth, persistence, embedding and retrieval paths work
end-to-end without Docker. It does **not** prove inference.

### 1.7 Compose mount integrity (CI, automated)

`docker-compose.yml` bind-mounts host paths (`./database`, `./deployment/Caddyfile`)
into containers. When such a path is missing, Docker creates a *directory* at
that location and the container fails (`could not read from input file: Is a
directory` for PostgreSQL). A path hidden by `.gitignore` never reaches a fresh
clone at all. CI therefore fails the build when:

- a `./…` path mounted by compose does not exist on disk, or
- it exists but is not tracked by git, or
- `database/init.sql` is missing, untracked, or does not enable pgvector.

This was added in 1.0.2 after a real fresh-VPS install failed with exactly that
`Is a directory` error — `*.sql` in `.gitignore` had silently excluded
`database/init.sql`, so Docker mounted a directory instead of the script.

### 1.8 Caddyfile validation (CI, automated)

CI runs `caddy validate` with the `caddy:2-alpine` image on
`deployment/Caddyfile`, using dummy `API_DOMAIN`/`ADMIN_DOMAIN`/`CONTACT_EMAIL`.
This catches heredoc, quoting and duplicate-site mistakes that would otherwise
only appear as a crash-looping `caddy` container after deployment. Added in
1.0.3 together with the HTML landing page for `GET /`.

### 1.9 CI pipeline (GitHub Actions, executed on the pull request)

All jobs pass on GitHub-hosted runners (`Ubuntu latest`, Python 3.12, Node 22):

| Job | What it proves |
| --- | --- |
| Backend lint & syntax | ruff error rules clean, `compileall` OK |
| Backend unit & API tests | 24 tests with **pinned** `requirements.txt` on Python 3.12 |
| Dashboard build | `npm ci` + production Vite build, artifact uploaded |
| Docker images build | compose config validation, both images build |
| Container boot (CI) | backend image starts on SQLite, `/healthz`, `/health`, `/openapi.json` respond, process runs as UID 10001, admin + sources seed logged |
| Container boot (CI) | dashboard image serves the SPA over nginx |
| Dependency & secret scan | pip-audit, npm audit, no tracked secrets |
| Shell checks | `bash -n` for every script, executable bits |

Run logs: `Actions` tab on the pull request.

### 1.10 Security checks executed

* Unauthenticated `/v1/models` → `401`.
* Research source `http://169.254.169.254/latest/meta-data/` → `400`.
* Secret settings returned masked; masked PUT leaves the stored secret intact.
* WhatsApp webhook without a matching verify token → `403`.
* `git ls-files` / `git grep` secret scan (also enforced in CI) — no tracked
  `.env`, keys or tokens.

---

## 2. NOT executed (and why)

| Item | Why not run | How to verify on your VPS |
| --- | --- | --- |
| Full `docker compose up` (all 8 services) | No Docker daemon in the build sandbox; CI boots only the backend/dashboard images individually | `docker compose build && docker compose up -d` then `./status.sh` |
| Builder against a real runner | `backend/tests/test_build_e2e.py` (opt-in, `KATSU_SANDBOX_E2E=1`) — run in CI by the `AI builder end-to-end (real sandbox)` job: builds a website ZIP, installs `six` from PyPI as an auto-approved high-risk command, pauses on an unknown host, refuses `/proc`, cleans the workspace, and renders an MP4 (`KATSU_E2E_VIDEO=1`) | `KATSU_SANDBOX_E2E=1 SANDBOX_URL=http://127.0.0.1:8100 SANDBOX_TOKEN=… pytest tests/test_build_e2e.py -q` |
| Sandbox image inside Compose | CI builds the image, boots it, runs `sandbox/smoke_test.py` (build → upload → blocked commands → timeout → ZIP → cleanup) and asserts non-root + no bind mounts; the full Compose wiring (backend ↔ sandbox over the internal network) is only exercised on the VPS | `docker compose up -d sandbox backend` then Dashboard → Builder & sandbox → create job → approve → `echo hi` → Download ZIP |
| ffmpeg render inside the sandbox | No ffmpeg in the build sandbox (image installs it; CI asserts presence via `/health`) | Job → `ffmpeg -y -f lavfi -i testsrc=size=640x360:rate=25 -t 3 -pix_fmt yuv420p demo.mp4` → ZIP |
| Real local inference (Ollama) | No Ollama runtime / model weights available | `./scripts/katsu pull qwen2.5:1.5b` then `bash tests/smoke.sh` |
| External provider call | No provider API keys | Dashboard → Providers → add + **Test**, then chat with `model` set explicitly |
| Provider fallback under failure | Needs two live providers | Add provider A (wrong key) + B (valid), priority 1/2, expect B to answer |
| Telegram live delivery | No bot token | `python3 integrations/telegram/set_webhook.py`; dashboard *Send test message* |
| Swagger **Authorize** in a real browser | Headless only: assertions cover the schema (`securitySchemes` present, `security` on protected paths) and that a raw `sk-katsu-…` key authenticates (`/v1/models` → 200, `/v1/auth/me` → the key owner). Clicking the button itself is browser behaviour | Open `/docs` → **Authorize** → paste a key → `GET /v1/models` → **Execute** (expect 200 + model list) |
| WhatsApp Cloud API delivery | No Meta business account | Dashboard test send; webhook verify from Meta console |
| Let's Encrypt issuance | No public domain/VPS | `docker compose logs caddy` after DNS points to the VPS |
| Caddy HTTPS routing / HSTS | Same | `curl -I https://<API_DOMAIN>/health` |
| Firewall 22/80/443 only | No UpCloud instance | `sudo ufw status` + UpCloud firewall UI + external port scan |
| Full backup → restore round-trip | Requires Docker volumes | `sudo bash backup.sh`, destroy a test row, `sudo bash restore.sh`, verify row back |
| VPS reboot recovery | No VPS | `sudo reboot`, reconnect, `./status.sh` |
| CPU/RAM under load | No VPS/model | `docker stats`, `htop` during chat + research run |
| Installer on fresh Ubuntu 22.04 | No VM in sandbox | Run `sudo bash install.sh` on a scratch VPS — this is the main acceptance test |
| Idempotent re-install | Same | Run `sudo bash install.sh` twice; confirm DB rows, `.env`, admin and API key survive |
| Cloudflare DNS automation | No Cloudflare token | Installer with `cloudflare` DNS provider, or test with a scoped token |
| Auto-merge / PR merge | Prohibited by project rules | Owner reviews and merges manually |

Any statement in the repository that an item "works" refers to implementation
and code review, not to a live third-party verification, unless listed in
section 1.

---

## 3. Acceptance test script (run on the VPS)

```bash
# 1. Install (fresh VPS)
sudo bash install.sh

# 2. Idempotency
sudo bash install.sh --yes        # data must survive

# 3. Health + scripts
./status.sh
sudo bash backup.sh

# 4. End-to-end API
export KATSU_API_BASE=https://ai-api.example.com/v1
export KATSU_API_KEY=$(sudo cat .initial-api-key)
bash tests/smoke.sh

# 5. Reboot recovery
sudo reboot && ./status.sh

# 6. Restore drill
sudo bash restore.sh --yes
```

`tests/smoke.sh` checks health, auth enforcement, models, non-streaming and
streaming chat, embeddings, memory persistence, knowledge search and usage
accounting in one run.

---

## 4. Known gaps / limitations (honest list)

1. **Embedding quality** — the default encoder is a hashing vectoriser, not a
   neural model. It retrieves reliably for lexical/documentation queries (proven
   in tests) but will not match deep paraphrases. Swap
   `services/embeddings.py` for a transformer encoder if needed; re-index
   documents afterwards.
2. **Browser-based research** — only HTTP extraction is shipped (RSS/HTML/JSON).
   No headless Chromium container: it does not fit the RAM budget and public
   docs/RSS do not require JS rendering.
3. **Streaming usage accounting** — token counts for streamed external responses
   depend on the provider returning usage in the stream; when absent, usage is
   not estimated.
4. **MFA** — not implemented. The installer/dashboards rely on strong passwords
   + JWT; adding TOTP is a documented follow-up. The install wizard only records
   the intent.
5. **Alembic baseline** — an autogenerated initial revision
   (`backend/alembic/versions/b3b8bb4ef779_initial_katsu_schema.py`) was created
   and `alembic upgrade head` was executed against a fresh SQLite database
   (15 application tables + `alembic_version`). The backend additionally calls
   `create_all` on boot for additive safety. Remember to generate a new revision
   for every future schema change.
6. **WhatsApp 24-hour window** — business-initiated messages outside the customer
   service window need approved templates; KATSU only replies to inbound
   messages.
7. **Docker image pinning** — `ollama/ollama:latest` should be pinned to a digest
   for reproducible production builds.
8. **Single-node only** — no horizontal scaling; the design target is one
   4 vCPU / 8 GB VPS.
