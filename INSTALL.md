# Installation

KATSU AI Autopilot installs on a **fresh Ubuntu 22.04 LTS VPS** with one
command. This guide covers prerequisites, the wizard, DNS/HTTPS, non-interactive
installs, manual installation and troubleshooting.

---

## 1. Prerequisites

| Item | Minimum | Recommended (UpCloud trial) |
| --- | --- | --- |
| OS | Ubuntu 22.04 LTS x86_64 | same |
| CPU | 2 vCPU | 4 vCPU |
| RAM | 4 GB | 8 GB |
| Disk | 20 GB | 40 GB |
| GPU | not required | not required |
| Access | root/sudo, SSH | SSH key, port 22 restricted to your IP |
| DNS | 2 records | API + dashboard A records |

The installer checks these and warns (it only aborts on fatal problems such as
unsupported architecture or missing privileges).

### DNS records

Create **before** or during install (Cloudflare automation is optional):

```
A  ai-api.example.com     -> <VPS IPv4>
A  ai-admin.example.com   -> <VPS IPv4>
```

If you use Cloudflare proxying (orange cloud), TLS still works but Caddy's
HTTP-01 challenge can be affected; **DNS-only (grey cloud)** is the safest
default for API traffic.

### Ports

| Port | Exposure | Purpose |
| --- | --- | --- |
| 22 | restricted to your IP | SSH |
| 80 | public | ACME HTTP-01 + redirect to 443 |
| 443 | public | API + dashboard |

PostgreSQL, Redis, Ollama and the research worker are **never published** — they
live on the internal Docker network only.

---

## 2. Interactive install

```bash
ssh root@<vps-ip>
git clone <your-repo-url> /opt/katsu-ai
cd /opt/katsu-ai
sudo bash install.sh
```

The wizard asks six groups of questions. **Every integration is optional** — press
Enter to accept defaults or skip.

### A. Domain configuration

* API domain (e.g. `ai-api.example.com`)
* Admin dashboard domain (e.g. `ai-admin.example.com`)
* Contact email for Let's Encrypt
* DNS provider: `manual` or `cloudflare`

Choosing `cloudflare` asks for a **Zone.DNS Edit** API token (least privilege)
and the zone name; the installer creates/updates the A records and verifies
resolution. Tokens are never logged and are only written to `.env` if you
explicitly opt in.

### B. Administrator

* Admin email (a real domain — reserved TLDs like `.local` are rejected)
* Admin password (Enter generates a strong one)

MFA/TOTP is **not** implemented in this release — use a long unique password and
restrict dashboard access at the network level if required.

### C. AI configuration

* Enable local AI? Which model: Qwen2.5 1.5B (recommended), Qwen2.5 3B, Llama 3.2 1B
* Enable external providers? (credentials added later in the dashboard)
* Routing policy: hybrid / local-only / external-only
* Automatic fallback on provider failure

Only **one** model is downloaded — never the whole catalogue.

### D. Learning configuration

* Enable autonomous web research?
* Interval: 1 / 3 / 6 / 12 / 24 hours
* Require admin approval before new knowledge is searchable (default **yes**)

Research updates the RAG knowledge base only; it never retrains weights or
overrides system instructions.

### E. Integrations

* Telegram bot token (+ generated webhook secret)
* WhatsApp Cloud API access token, phone number ID, verify token

Both can be skipped and configured later from the dashboard.

### F. Backup

* Local backup directory (default `./backups`)
* Retention in days
* Optional daily cron at 03:15
* Optional remote rsync target

### What the installer does

1. Installs base packages and Docker Engine + Compose plugin
2. Generates secrets (`SECRET_KEY`, `POSTGRES_PASSWORD`) once and preserves them
3. Writes `.env` (mode `600`)
4. Builds backend, dashboard and worker images
5. Starts PostgreSQL + pgvector, Redis, Ollama, backend, dashboard, Caddy
6. Waits for health, pulls the selected model
7. Verifies DNS, lets Caddy obtain HTTPS certificates
8. Seeds the admin account and creates the first API key (root-only
   `.initial-api-key`, printed once)
9. Schedules backups if requested

### Output

```
API base URL       https://ai-api.example.com/v1
Admin dashboard    https://ai-admin.example.com
API docs           https://ai-api.example.com/docs
Admin login        admin@example.com
Initial API key    sk-katsu-...   (shown once)
```

---

## 3. Idempotency — re-running is safe

`sudo bash install.sh` again (or after a `git pull`):

* Reuses `.env`, `SECRET_KEY`, database password and generated admin password
* **Never** drops the database, memory, documents, API keys or admin account
* Rebuilds images and restarts services with the new code
* Preserves the existing `.initial-api-key`

To change an admin password afterwards use the dashboard (Users) — the seeder
only creates a missing account, it never resets credentials.

---

## 4. Non-interactive / automated install

```bash
sudo API_DOMAIN=ai-api.example.com \
     ADMIN_DOMAIN=ai-admin.example.com \
     CONTACT_EMAIL=ops@example.com \
     KATSU_ADMIN_EMAIL=ops@example.com \
     KATSU_ADMIN_PASSWORD='strong-password' \
     OLLAMA_DEFAULT_MODEL=qwen2.5:1.5b \
     RESEARCH_ENABLED=true \
     bash install.sh --yes
```

Any variable in `.env.example` can be passed this way. `--yes` never prompts and
never deletes existing data.

---

## 5. Manual installation (advanced)

```bash
cp .env.example .env
# edit .env: SECRET_KEY, POSTGRES_PASSWORD, domains, admin credentials
chmod 600 .env
docker compose build
docker compose up -d
docker compose exec ollama ollama pull qwen2.5:1.5b
```

Then create the first API key:

```bash
TOKEN=$(curl -s -X POST https://$API_DOMAIN/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d "{\"email\":\"$ADMIN_EMAIL\",\"password\":\"$ADMIN_PASSWORD\"}" | jq -r .access_token)

curl -s -X POST https://$API_DOMAIN/v1/api-keys \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"first-key","daily_limit":1000,"monthly_limit":20000}'
```

Expose only 80/443 (Caddy) and your SSH port in the cloud firewall.

---

## 6. Adding external providers

Dashboard → **Providers** → add:

| Field | Example |
| --- | --- |
| name | `openrouter` |
| base_url | `https://openrouter.ai/api/v1` |
| api_key | `sk-or-...` (stored encrypted) |
| models | `openai/gpt-4o-mini,anthropic/claude-3.5-sonnet` |
| priority | `1` (lower wins) |
| cost per 1K tokens | optional, for spend tracking |

Use **Test** to verify connectivity, then set priorities/fallbacks. The router
prefers local for simple prompts and external providers for complex ones when
`ROUTER_DEFAULT=hybrid`.

---

## 7. HTTPS and certificates

Caddy requests certificates automatically once DNS resolves to the VPS.

```bash
docker compose logs caddy | tail -n 40
```

If certificates fail:

1. `getent hosts ai-api.example.com` should return the VPS IP
2. Ports 80 and 443 must be open in *both* ufw and the UpCloud firewall
3. Cloudflare proxy can interfere with HTTP-01 — set DNS-only or use a DNS challenge
4. Check for another web server on port 80: `ss -ltnp | grep :80`

---

## 8. Post-install checklist

```bash
./status.sh
KATSU_API_BASE=https://ai-api.example.com/v1 KATSU_API_KEY=sk-katsu-... bash tests/smoke.sh
```

- [ ] Dashboard login works
- [ ] `GET /v1/models` lists `auto` and the local model
- [ ] Chat completes from the local model
- [ ] External provider test succeeds (if configured)
- [ ] Knowledge upload → search returns the document
- [ ] Memory add → search → delete
- [ ] `sudo ./backup.sh` produces an archive
- [ ] Firewall exposes only 22/80/443

---

## 9. Troubleshooting

| Symptom | Diagnosis |
| --- | --- |
| `docker compose ps` shows restarting backend | `docker compose logs backend` — usually a database URL or secret problem |
| 502 from Caddy | backend unhealthy: `docker compose exec backend curl -s localhost:8000/health` |
| Chat returns “local model unavailable” | model not pulled: `./scripts/katsu pull qwen2.5:1.5b` |
| Slow first response | CPU model load (5–20 s); later calls are faster |
| Out of memory | use Qwen2.5 1.5B or Llama 3.2 1B; keep `OLLAMA_MAX_CONCURRENT=1` |
| Telegram 403 | webhook secret mismatch — re-register from the dashboard |
| WhatsApp verification fails | verify token mismatch with Meta configuration |
| Installer aborted | log at `/var/log/katsu-install.log`; re-run after fixing |

Logs rotate automatically via Docker's `json-file` driver defaults with the
compose-level `logging` options; see `docs/OPERATIONS.md`.

---

## 10. Uninstall

```bash
sudo bash uninstall.sh            # stops containers, keeps data
sudo bash uninstall.sh --purge    # deletes volumes, backups, .env (2 confirmations)
```
