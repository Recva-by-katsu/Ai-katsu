# Migrating to a new VPS

The UpCloud trial instance is not permanent. Everything that matters is
portable: database dump, application data volume, configuration archive, models
by name (re-downloadable).

## 0. Before you start

On the **old** VPS:

```bash
cd /opt/katsu-ai
sudo bash backup.sh
ls -lh backups/            # newest katsu-backup-*.tar.gz
```

Copy the newest archive somewhere safe (your workstation or object storage):

```bash
scp root@OLD_IP:/opt/katsu-ai/backups/katsu-backup-*.tar.gz ./
```

Also record the installed models from the archive's `MANIFEST`:

```bash
tar xzOf katsu-backup-<stamp>.tar.gz ./MANIFEST
```

## 1. Prepare the new VPS

* Ubuntu 22.04 LTS, 4 vCPU / 8 GB / 40 GB recommended
* SSH access as root/sudo
* Same DNS names (recommended) — update A records to the new IP when ready
* Open 22 (restricted), 80, 443

## 2. Install the stack

```bash
ssh root@NEW_IP
git clone <repo-url> /opt/katsu-ai
cd /opt/katsu-ai

# Use the SAME domains; the admin account is recreated from .env but data comes from the restore.
sudo bash install.sh
```

During the wizard:

* use the same API/dashboard domains
* it is fine to skip model download (you will pull it explicitly later)
* skip integrations if you plan to restore them from the config archive

## 3. Stop the app before restoring

```bash
docker compose stop backend research-worker dashboard
```

## 4. Restore

Copy the archive to the new host, then:

```bash
sudo bash restore.sh /root/katsu-backup-<stamp>.tar.gz
# choose --with-config if you also want the old .env / Caddyfile restored
```

The restore script keeps a safety backup of the fresh install, restores
PostgreSQL, restores `/app/data`, restarts everything and waits for health.

> Restoring `.env` overwrites the new `POSTGRES_PASSWORD`. If you restore the
> config, run `docker compose up -d --force-recreate db backend` afterwards — the
> database volume already contains the matching role password from the dump, so
> using the old `.env` is the consistent choice.

## 5. Re-pull models

```bash
docker compose exec ollama ollama pull qwen2.5:1.5b
./scripts/katsu models
```

## 6. Verify

```bash
./status.sh
export KATSU_API_BASE=https://ai-api.example.com/v1
export KATSU_API_KEY=$(sudo cat .initial-api-key)
bash tests/smoke.sh
```

Check in the dashboard:

* users and roles present
* API keys present (they still work — hashes restored)
* knowledge documents count and a search hit
* memory entries
* providers listed; press **Test** on one
* usage history
* audit log

## 7. Switch DNS

Update the A records to the new IP. Caddy re-issues certificates automatically
on the new host. Keep the old VPS running (but stopped or firewalled) until DNS
has propagated and smoke tests pass.

## 8. Decommission the old VPS

```bash
# on the old host, after successful cutover
sudo bash uninstall.sh          # containers removed, data retained locally
```

Do not delete the old host until you have a verified backup stored off-box.

---

## Alternative: deploy an approved release only

If the new host should run an exact tagged release instead of the current
checkout:

```bash
sudo bash deployment/deploy.sh \
  --repo <git-url> \
  --release v1.0.0 \
  --dir /opt/katsu-ai
```

Then run the restore steps above (the script keeps the existing `.env` and
creates a backup before rebuilding).
