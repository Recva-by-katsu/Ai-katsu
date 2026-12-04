# Operations

Day-to-day running of a KATSU AI deployment.

## 1. Daily checks

```bash
./status.sh            # services, health, models, resources, last backup
./status.sh --json     # machine-readable for monitoring agents
```

`status.sh` reports: container states, `/healthz`, endpoints, installed models,
disk/memory/load, per-container CPU/RAM, last backup and alerts (low disk,
exited services).

## 2. Logs

```bash
docker compose logs -f backend
docker compose logs -f research-worker
docker compose logs --tail=100 caddy
./scripts/katsu logs caddy
```

Rotation is handled by Docker: `json-file`, `max-size=10m`, `max-file=3` per
container (≈30 MB per service). Installer log:
`/var/log/katsu-install.log` (root, mode 600). Backup cron log:
`/var/log/katsu-backup.log`.

## 3. Backup

```bash
sudo bash backup.sh            # manual
sudo bash backup.sh --quiet    # cron mode
```

Contents of `backups/katsu-backup-<UTC>.tar.gz`:

* `database.sql.gz` — full `pg_dump` (schema + data, `--clean --if-exists`)
* `appdata.tar.gz` — `/app/data` volume (uploads, dataset files, artifacts)
* `config/.env`, `docker-compose.yml`, `Caddyfile`, `.initial-api-key`
* `MANIFEST` — timestamp, host, git commit/branch, installed models

Retention prunes only files matching `katsu-backup-*.tar.gz` older than
`BACKUP_RETENTION_DAYS`. Optional `BACKUP_REMOTE` rsync target copies each
archive off-box. Model binaries are **not** backed up (re-pull them).

The installer can schedule daily 03:15 runs via `/etc/cron.d/katsu-backup`.

## 4. Restore

```bash
sudo bash restore.sh                       # pick from a list
sudo bash restore.sh backups/katsu-backup-20261116T031500Z.tar.gz
sudo bash restore.sh <archive> --with-config   # also restore .env etc.
```

Restore: verifies the archive, takes a **safety backup of current state**, stops
app containers, restores Postgres, restores the data volume, restarts and waits
for health. It asks you to type `RESTORE` unless `--yes` is given.
With `--with-config`, the current `.env` is preserved as
`.env.pre-restore-<timestamp>`.

After restore, re-pull models that the MANIFEST lists:

```bash
docker compose exec ollama ollama pull qwen2.5:1.5b
```

## 5. Update

```bash
sudo bash update.sh                    # fast-forward current branch
sudo bash update.sh --ref v1.0.0       # deploy a reviewed tag
```

Steps: refuse dirty tree → fetch → check out ref → backup → rebuild → migrate
(`alembic upgrade head`) → restart → health check. On failure it prints the
rollback commands (`git checkout <old-sha> && docker compose up -d --build`).

Production policy: deploy only reviewed/merged refs. `deployment/deploy.sh`
implements the same flow for a clean clone (`--repo`, `--release`, `--dir`).

## 6. Resource tuning

| Situation | Change |
| --- | --- |
| OOM / slow generation | use `qwen2.5:1.5b` or `llama3.2:1b`, set `OLLAMA_MAX_CONCURRENT=1`, reduce `OLLAMA_CONTEXT_LENGTH` |
| Slow research competing with chat | raise `RESEARCH_INTERVAL_HOURS`, disable research, or `docker compose stop research-worker` |
| Many concurrent API clients | raise backend CPU limit (cap 3), keep DB limits, consider an external provider for bursts |
| Disk filling | lower backup retention, prune images: `docker image prune -f`, check `du -sh /var/lib/docker/volumes/*` |
| Too many tokens spent externally | lower per-key quotas, add provider cost fields, set `ROUTER_DEFAULT=local` |

Container limits live in `docker-compose.yml` (`deploy.resources.limits`).
Redis uses `maxmemory 256mb` + `allkeys-lru`.

## 7. Model management

```bash
./scripts/katsu pull qwen2.5:3b
./scripts/katsu models
docker compose exec ollama ollama rm qwen2.5:3b
```

Pull/delete via Dashboard → Models. Set `OLLAMA_DEFAULT_MODEL` in `.env` and restart the backend to change the default. Only one model stays loaded
(`OLLAMA_MAX_LOADED_MODELS=1`); switching is automatic on request.

## 8. Database maintenance

```bash
./scripts/katsu psql
# inside psql:
#   SELECT count(*) FROM documents;
#   VACUUM ANALYZE;
```

Alembic: `docker compose run --rm --no-deps backend alembic upgrade head`.
The backend also calls `create_all` on boot (additive only, never destructive).

## 9. Monitoring & alerts

* Uptime check: `GET https://<API_DOMAIN>/health` → 200, `status` field.
* Container health: `docker compose ps`, `docker inspect --format '{{.State.Health.Status}}'`.
* `status.sh --json` outputs `healthy`, `services[]`, `disk_free_mb`,
  `mem_available_mb`, `last_backup` for external monitors.
* Suggested alerts: disk < 3 GB, any exited service, health non-200 for 5 min,
  backup older than 48 h.

## 10. Restart & reboot behaviour

All services use `restart: unless-stopped`, so a VPS reboot brings the stack
back automatically (Docker is enabled at boot by the installer). Verify after a
maintenance reboot:

```bash
sudo reboot
# after reconnect
./status.sh
```

Model reload happens on first request after a reboot (adds a few seconds).

## 11. Uninstall

```bash
sudo bash uninstall.sh            # removes containers, keeps volumes + config
sudo bash uninstall.sh --purge    # volumes, backups, .env (two confirmations)
```

## 12. Troubleshooting quick reference

| Symptom | Command |
| --- | --- |
| 502 from Caddy | `docker compose logs backend`; `docker compose exec backend curl -s localhost:8000/health` |
| Dashboard blank | `docker compose logs dashboard`; check nginx proxy to backend |
| Quota 429 for admin testing | create a new API key with higher limits |
| Provider 502 | `POST /v1/admin/providers/{id}/test`; check base_url, key, model list |
| Research adds nothing | `GET /v1/admin/research/runs` for errors; check source URLs; approval gate |
| Duplicate knowledge | fingerprints dedupe per owner — delete the old document first |
| Certs not issued | DNS, ports 80/443, Cloudflare proxy mode |
| Dashboard stuck on the login card after signing in | Fixed in 1.0.4 (the dashboard is on the new build after `git pull && docker compose up -d --build dashboard`). Hard-refresh the browser; the token alone does not re-render the layout. |
| Opening the API domain downloads a file / shows garbage | `curl -sS -o /dev/null -D- https://<API_DOMAIN>/`. Expect `200` + `content-type: text/html`. If you see `application/octet-stream`, or a certificate issued by Cloudflare, you are not reaching Caddy: check `dig +short <API_DOMAIN>` (must be the VPS IP) and turn off the orange cloud, or set Cloudflare SSL mode to *Full (strict)*. Fixed in 1.0.3 for the app/Caddy body itself. |
| `db` unhealthy / install aborts | `docker compose ps -a`; `docker compose logs --tail=100 db`. If the log ends with `could not read from input file: Is a directory`, `./database/init.sql` was a *directory* on the host (created by Docker because the file was missing): `rm -rf database && sudo bash install.sh` recreates it. Fixed for good in 1.0.2. |
| `type "vector" does not exist` | `docker compose exec -T db psql -U katsu -d katsu -c 'CREATE EXTENSION IF NOT EXISTS vector;'` |
| Running out of DB connections | raise `max_connections` or lower the SQLAlchemy pool size in `.env` |

## 13. Builder & sandbox (v1.2.0)

The AI builds projects inside the `sandbox` container and stores the finished ZIP
on the `katsu_data` volume at `/app/data/builds/<build-id>.zip`.

```bash
# is the runner healthy and which tools does it have?
docker compose exec sandbox curl -fsS http://localhost:8100/health | python3 -m json.tool

# how much space are finished builds using?
docker compose exec backend du -sh /app/data/builds
docker compose exec backend ls -lh /app/data/builds | tail -n 20

# remove the oldest ZIPs (the DB row stays; download would 404 afterwards)
docker compose exec backend find /app/data/builds -name '*.zip' -mtime +30 -delete

# what is the runner doing right now?
docker compose logs sandbox --tail=100
```

Notes:

* The workspace inside the sandbox volume is deleted automatically as soon as a
  build is archived; only the ZIP on `katsu_data` remains. Deleting a build from
  the dashboard (**AI builder → Hapus**) removes both the ZIP and the record.
* One build runs at a time (`BUILD` semaphore) so chat keeps answering. Builds
  waiting for an admin (`waiting_approval`) do not block the queue — they are
  simply idle until someone approves them.
* Sizing: a lean website ZIP is a few KB; an `npm`/`pip` project easily reaches
  tens of MB. `BUILD_MAX_ZIP_MB` (50) caps a single result; `BUILD_DAILY_LIMIT`
  (5/user/24 h) caps the rate. A 4 vCPU / 8 GB box handles a handful of builds
  per hour comfortably; a video render is the most expensive step.
* A backend restart marks in-flight builds `failed` ("terputus karena backend
  restart"). Users just press **Build sekarang** again — nothing is corrupted.
* If the runner is unhealthy, builds fail fast with `sandbox tidak bisa
  dihubungi`. `./status.sh` now prints a **Builder sandbox** line.

### 8 GB VPS profile

Compose caps Ollama at 3.5 GiB and a single resident model, with one local
inference at a time; the default 3B model prioritizes quality. Switch to the 1.5B model if latency
or memory is too high, and measure on your VPS. Containers share the same physical 4 vCPUs: CPU limits are caps, not
reservations. Watch `docker stats`, host RAM/swap and disk use during inference
and builds; 300 GB disk capacity does not increase available RAM. The sandbox
is capped at 1 GiB, so large builds may fail and require adjusted limits.
