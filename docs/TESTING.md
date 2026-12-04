# Testing and deployment status

## Run locally

```bash
python -m venv .venv
.venv/bin/pip install -r backend/requirements.txt pytest==8.3.4 ruff==0.8.6
(cd backend && ../.venv/bin/pytest tests/ -q)
.venv/bin/ruff check backend/app sandbox/runner.py --select E9,F63,F7,F82,F401
(cd dashboard && npm ci --no-audit --no-fund && npm run build)
for f in install.sh update.sh backup.sh restore.sh status.sh uninstall.sh installer/*.sh; do bash -n "$f"; done
```

The current cleanup was tested with Python 3.11 and Node 22: **106 passed,
7 skipped** backend tests (the skipped tests require a real sandbox container),
dashboard production build, lint and shell syntax checks. Tests use SQLite and
mock external dependencies; the runner output and timeout test runs a local
subprocess, not a container isolation test. The suite covers removed routes,
OpenAPI and Markdown downloads, quota on streamed requests, role restrictions,
rate limiting, bounded output, authentication, knowledge and builder behavior.

## Not verified in this environment

There is no Docker daemon, real VPS, running Ollama model, TLS domain or external
provider credential here. The following need separate acceptance tests:

- Full Compose startup and the tuned limits on the actual 4 vCPU / 8 GB VPS.
- Real local inference, vision model, provider calls and provider fallback.
- Sandbox container isolation and real builder end-to-end suite after the changes.
- HTTPS issuance, firewall, reboot recovery, and fresh Ubuntu installation.
- Backup **and restore** round trip, model pulls, load, RAM and disk monitoring.

The repository contains GitHub Actions jobs for container and builder tests, but
that does not establish that the current changes or a particular VPS passed them.
Do not interpret a unit-test pass as proof of production isolation or reliability.

## Suggested VPS acceptance

1. Back up existing data and `.env` before updating. Telegram/WhatsApp and
   fine-tuning data are deliberately not deleted automatically.
2. On a test VPS, run the installer and `docker compose ps`; inspect
   `docker compose logs` and `./status.sh`.
3. Pull the chosen model, then run `bash tests/smoke.sh` with a valid API key.
   Exercise streaming, RAG, model pull/delete, download both API documents,
   and a small builder job if you choose to enable it.
4. Watch `docker stats`, host memory/swap and disk use under simultaneous chat
   and a build. Tune limits only after measuring the actual model and workload.
5. Perform a backup and restore on disposable data, then test reboot recovery.
6. Only expose publicly after reviewing `SECURITY.md`, especially sandbox
   limitations and secret storage. Disable the sandbox/builder if not needed.
