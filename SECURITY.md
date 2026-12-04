# Security

KATSU AI Autopilot is designed for a single-tenant-owned, multi-user deployment.
This document describes the threat model, the controls that are implemented, how
to verify them, and the known limitations.

---

## 1. Attack surface

| Exposed to the internet | Not exposed |
| --- | --- |
| `443` — Caddy → API + dashboard | PostgreSQL (5432) |
| `80` — ACME + redirect | Redis (6379) |
| `22` — SSH (restrict to your IP) | Ollama (11434) |
| | research worker (no listener) |
| | backend/dashboard (internal `expose` only) |
| | sandbox runner (8100, internal only, token auth) |

Only Caddy publishes ports. All other services use Docker's internal network and
`expose`, so `docker compose ps` shows no host port for the database, cache,
model runtime, backend or worker.

---

## 2. Authentication & sessions

* **Passwords**: bcrypt via passlib; never stored or logged in plaintext.
* **Dashboard sessions**: JWT (`HS256`, 24 h) signed with `SECRET_KEY`. Rotating
  `SECRET_KEY` invalidates all sessions.
* **API keys**: `sk-katsu-<32 bytes base64url>`; only a SHA-256 hash and a short
  prefix are persisted. The raw key is shown exactly once (creation/rotation).
  Keys support expiry, revocation, rotation, per-key quotas and provider
  allow-lists.
* **Roles**: `super_admin` > `admin` > `user`. Admin endpoints use
  `require_admin`, destructive user management uses `require_super_admin` where
  appropriate. Only super admins may grant or modify the super-admin role.
* **Failed logins** return a generic `401` (no account enumeration).
* **Audit log**: logins, user/role changes, key creation/rotation/revocation,
  uploads, provider changes and research runs are recorded with actor, action, detail and IP.

Recommended hardening:

* Restrict SSH to your IP / use keys only.
* Set `RATE_LIMIT_PER_MINUTE` low enough for your traffic (default 120).
* Rotate the initial API key after onboarding (Dashboard → API Keys → Rotate).

---

## 3. Secrets management

| Secret | Storage |
| --- | --- |
| `.env` (DB password, `SECRET_KEY`, admin bootstrap) | mode `600`, root-only, git-ignored |
| Provider API keys | encrypted (HMAC-derived stream cipher) in the database |
| API keys | SHA-256 hash only |
| Initial API key | `.initial-api-key`, mode `600`, printed once |
| Cloudflare token (optional) | only stored if you explicitly opt in during install |

Rules the project follows:

* `.env`, `.initial-api-key`, backups and data volumes are in `.gitignore`.
* CI fails if a tracked `.env`, `*.pem`, `*.key` or a private-key/`sk-…` pattern
  appears in source.
* Installer logs (`/var/log/katsu-install.log`, mode 600) never contain secret
  values — only “configured (value redacted)” markers.

Provider-key encryption is a legacy HMAC-derived stream without ciphertext
authentication; migrate it to an authenticated scheme before relying on it for
high-security deployments. It uses `SECRET_KEY`, so rotating that key also makes
existing provider credentials unreadable; re-enter them after rotation.

Rotating secrets:

```bash
# rotate JWT signing key (invalidates dashboard sessions)
NEW=$(openssl rand -hex 32)
sed -i "s/^SECRET_KEY=.*/SECRET_KEY=${NEW}/" .env
docker compose up -d backend research-worker

# rotate an API key
curl -X POST https://$API_DOMAIN/v1/api-keys/<id>/rotate \
  -H "Authorization: Bearer $JWT"
```

---

## 4. Transport & headers

* Caddy obtains and renews Let's Encrypt certificates automatically (HTTP-01).
* HSTS, `X-Content-Type-Options: nosniff`, `X-Frame-Options`, `Referrer-Policy`
  and server-header suppression are set per site block.
* HTTP → HTTPS redirect is automatic.
* SSE responses are explicitly unbuffered (`flush_interval -1`, nginx
  `proxy_buffering off`) so streaming is not delayed or truncated.

---

## 5. Input validation & uploads

* All request bodies are validated with Pydantic models (types, enums, lengths).
* SQLAlchemy parameterises every query — no string concatenation of SQL.
* Uploads: extension allow-list (`.pdf .txt .docx .md .markdown .html .htm`),
  size cap (25 MB), empty-file rejection, extraction failure → `422`.
* File names are stored as titles only; nothing is executed or shelled.

---

## 6. Tenant isolation

* Every memory entry, document, chunk, usage record and API key is owned by a
  user id (`owner_id`/`user_id`).
* Retrieval filters: `owner_id == caller` **or** (`is_global` **and**
  `is_approved`). Admins may see all, by design.
* Chat, memory, knowledge, usage and key endpoints enforce ownership before
  read/write; cross-tenant IDs return `404`.

---

## 7. SSRF & web-research safety

The research fetcher (`backend/app/services/research.py`) enforces:

1. **Scheme allow-list**: `http`/`https` only.
2. **Host blocklist**: `localhost`, `127.*`, `169.254.*` (cloud metadata),
   `.internal`, `.local`, and any configured blocklist entries.
3. **DNS resolution check**: resolves the host and rejects private, loopback,
   link-local, reserved and multicast addresses (IPv4 and IPv6).
4. **Redirect limit** (3) with re-validation of each hop's host.
5. **Timeout** 20 s and **size cap** 2 MB to stop resource exhaustion.
6. **Content is untrusted**: scripts/styles/comments are stripped, text is
   normalised, instruction-like patterns (“ignore previous instructions”,
   “you are now…”, tool/role injection markers) are redacted before indexing.
7. **Approval gate**: with `RESEARCH_REQUIRE_APPROVAL=true` (default), fetched
   knowledge is stored but not searchable until an admin approves it.
8. **No weight modification**: web learning only writes RAG rows.

No CAPTCHA solving, no login/authentication bypass, no headless browser with
host access. HTTP-based extraction is the default; a browser container is not
shipped because it is not needed for public documentation/RSS and would consume
the limited RAM budget.

Research answers must distinguish sourced facts from generated interpretation:
the chat pipeline injects retrieved text as *context with citations*, and the
system prompt instructs the model to cite `[n]` sources and say when unsure.

---

## 8. Resource & denial-of-service controls

* slowapi rate limit per **real client IP** (`120/min` default). The limiter
  reads the first `X-Forwarded-For` entry written by Caddy/nginx (the backend is
  never published directly), so clients do not collapse into one shared bucket
  This relies on the proxy sanitizing untrusted forwarding headers; do not expose
  the backend directly, and re-check trusted proxy configuration if topology changes.
* Per-key daily/monthly quotas; exceeding them returns `429` **before**
  inference — never silently spending beyond limits.
* Ollama concurrency semaphore (`OLLAMA_MAX_CONCURRENT=1`), one resident model,
  context length cap (`4096`).
* Container limits: backend 1.5 CPU / 1280 MiB, Ollama 3 CPU / 3584 MiB, worker 0.5 CPU /
  256 MiB, dashboard 0.5 CPU / 128 MiB, DB 1 CPU / 768 MiB, sandbox 1.5 CPU / 1 GiB.
* Research runs cap pages per cycle and sleep between fetches so interactive
  requests keep priority. One worker only.
* Upload cap, fetch size cap, redirect cap, request timeouts on every external
  call (providers, Cloudflare).
* Log rotation: Docker `json-file` with `max-size=10m`, `max-file=3`.

---

## 9. Container hardening

* Backend runs as a non-root user (`uid 10001`).
* No service runs with `privileged: true`; no Docker socket is mounted into the
  app containers.
* Internal services publish no host ports.
* Images are pinned tags (`pgvector/pgvector:pg16`, `redis:7-alpine`,
  `caddy:2-alpine`, `python:3.12-slim`, `node:22-alpine`,
  `ollama/ollama:latest`). Pin `ollama` to a digest for reproducible production.
* CI builds both images and runs a dependency audit + secret scan on every PR.

Remaining recommendations for production:

* Add `read_only: true` + `tmpfs` where the image allows it.
* Use a private registry and image digests.
* Enable UpCloud firewall in addition to ufw (defence in depth).

---

## 10. Sandbox (AI build/execute runner)

The builder is the only place where AI-produced commands are executed. It is a
separate container, and the controls are deliberately layered:

* **No shared state.** The runner has no mount of the host filesystem, the
  Docker socket, `katsu_data` (app data) or the database. It receives
  `SANDBOX_TOKEN` and a private named volume at `/workspace`; the backend is the
  only caller. No port is published to the host.
* **Two independent vetting passes.** `backend/app/services/sandbox.py`
  classifies each command (`blocked` / `high` / `medium` / `low`) and
  `sandbox/runner.py` re-checks a deny list before executing. A command that
  reaches `execve` was approved by both.
* **Blocked outright:** `docker`/`podman`, `mount`, `systemctl`, `ssh`/`scp`,
  `sudo`/`su`, `nsenter`/`unshare`, kernel modules, firewall tools,
  `/proc` `/sys` `/dev`, writes to `/etc`, `chmod/chown … /`, user management,
  `crontab`, `rm -rf /`.
* **Approval gate.** `SANDBOX_REQUIRE_APPROVAL=true` means a job is `pending`
  until an admin approves it; no command runs before that, and high-risk
  commands (package installs, clones, downloads, unknown hosts) are refused
  while the job is pending.
* **Quotas and limits.** 60 commands/day/admin, 1–600 s timeout (process group
  killed on timeout, so background children die too), 200 KB captured output,
  25 MB uploads, 500 MB archive cap, 2 parallel executions.
* **No path escapes.** Job ids are `[A-Za-z0-9_-]{1,64}` and resolved under
  `/workspace`; uploads are reduced to their basename; archives skip symlinks.
* **Audit trail.** `sandbox.job.create`, `sandbox.job.approve`, `sandbox.exec`,
  `sandbox.exec.blocked`, `sandbox.exec.error`, `sandbox.archive`,
  `sandbox.job.delete` are written to `audit_logs` with actor and IP.
* **Non-root.** The container runs as `uid 10002`; CI asserts this plus "no host
  bind mounts" on every PR.

**User-facing builds (v1.2.0).** `/v1/builds` is available to every
authenticated user, because that is the feature: a user asks and the bot builds.
The blast radius stays bounded by the same policy — safe commands and
allow-listed installs run automatically, unknown hosts pause for an admin, and
escapes fail the build. Extra controls: `BUILD_DAILY_LIMIT` (5/24 h per user),
`BUILD_MAX_STEPS` (12), `BUILD_STEP_TIMEOUT` (300 s), one build at a time, ZIP
size cap (`BUILD_MAX_ZIP_MB`, 50) and full audit (`build.exec` per command).
Builds run as the requesting user; a non-admin cannot approve their own paused
command.

**ZIP storage.** Finished builds are written to `$KATSU_DATA_DIR/builds/<id>.zip`
(the `katsu_data` volume, same place as knowledge uploads), inside the backend
container only — never a host path. `DELETE /v1/builds/{id}` removes the ZIP and
wipes the sandbox workspace.

**Important:** regex command checks are not a security boundary. Jobs share a
container, workspace volume and network with other services. Untrusted code can
bypass textual checks; do not expose the builder to untrusted users. For stronger
isolation use per-job containers and enforced network restrictions, or disable it
with `BUILD_ENABLED=false` and `SANDBOX_ENABLED=false`.

Known limitation, stated plainly: the runner **has outbound network access**
because the operator authorised installing packages and pulling tools from
GitHub/PyPI/npm. That is a supply-chain surface, not a container escape: vet
what a job installs and prefer pinned versions. Egress filtering by hostname is
not implemented (Docker `internal` networks would also break installs); if you
need it, put the sandbox behind an HTTP proxy.
`SANDBOX_ALLOW_HOSTS` marks unknown hosts as high risk in the backend review,
which is a policy signal, not a network control.

---

## 11. Spending safety

* `cost_per_1k_input/output` per provider feed `estimated_cost` on every usage
  record; the dashboard shows totals and daily series.
* Quotas are enforced per key before dispatch.
* Routing respects provider priority, enable/disable flags and per-key
  `allowed_providers` — a user cannot route to a provider they are not allowed
  to use.
* `ROUTER_DEFAULT=local` gives a zero-cost, zero-egress mode.
* No component auto-purchases, auto-upgrades or contacts billing APIs.

---

## 12. What was verified vs. reviewed

Verified by automated tests / build:

* Unauthenticated requests are rejected (`401`).
* Login success/failure, disabled-account rejection.
* API key creation, listing, rotation, revocation.
* Quota accounting paths and reset logic (unit-level).
* SSRF rejection of `169.254.169.254` source URLs (`400`).
* Invalid upload types rejected (`400`); unreadable content (`422`).
* Tenant isolation in memory and knowledge list/search paths.
* Sandbox vetting: dangerous commands blocked, network installs gated by
  approval, invalid job ids rejected, empty workspace `404`, ZIP round trip.
* Builder: safe installs auto-run, unknown hosts pause the build, escapes fail
  it, tenant isolation (`403` for other users' builds), daily quota `429`,
  cancelled builds never resume, stale builds are marked failed after a restart.
* Sandbox container runs non-root (`uid 10002`) and bind-mounts no host path
  (CI job `sandbox-image`).
* No secrets tracked in git (CI check).

Reviewed but **not** executed in the build environment (see
`docs/TESTING.md`): live TLS issuance, firewall behaviour on UpCloud, real
penetration testing, load testing, and backup
restore on a real VPS.

---

## 13. Reporting a vulnerability

Do not open a public issue with exploit details. Contact the repository owner
privately with reproduction steps, affected version/commit, and impact. Expect
an acknowledgement before any public disclosure. Please test only against your
own deployment.
