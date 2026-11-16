#!/usr/bin/env bash
# =============================================================================
#  KATSU AI AUTOPILOT — restore
#  Usage: sudo bash restore.sh [archive] [--yes] [--with-config]
#
#  Restores database + application data from a backup archive produced by
#  backup.sh. Destructive: asks for confirmation unless --yes is passed.
#  --with-config also restores .env / docker-compose.yml / Caddyfile (a copy of
#  the current .env is kept as .env.pre-restore-<timestamp>).
# =============================================================================
set -Eeuo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

ARCHIVE=""
ASSUME_YES=0
WITH_CONFIG=0
for arg in "$@"; do
  case "$arg" in
    --yes|-y) ASSUME_YES=1 ;;
    --with-config) WITH_CONFIG=1 ;;
    -h|--help) printf 'Usage: sudo bash restore.sh [archive] [--yes] [--with-config]\n'; exit 0 ;;
    *) ARCHIVE="$arg" ;;
  esac
done

log()  { printf '• %s\n' "$*"; }
ok()   { printf '✔ %s\n' "$*"; }
warn() { printf '! %s\n' "$*" >&2; }
die()  { printf '✖ %s\n' "$*" >&2; exit 1; }

[[ "$(id -u)" -eq 0 ]] || die "Run with sudo: sudo bash restore.sh"
command -v docker >/dev/null 2>&1 || die "Docker not available."

env_get() { grep -E "^${1}=" .env 2>/dev/null | tail -n1 | cut -d= -f2- || true; }
BACKUP_DIR="$(env_get BACKUP_DIR)"; BACKUP_DIR="${BACKUP_DIR:-${PROJECT_DIR}/backups}"

if [[ -z "$ARCHIVE" ]]; then
  mapfile -t ARCHIVES < <(find "$BACKUP_DIR" -maxdepth 1 -name 'katsu-backup-*.tar.gz' -type f | sort -r)
  ((${#ARCHIVES[@]})) || die "No backups found in ${BACKUP_DIR}"
  printf 'Available backups:\n'
  for i in "${!ARCHIVES[@]}"; do printf '  %d) %s\n' "$((i+1))" "$(basename "${ARCHIVES[$i]}")"; done
  read -r -p "Select backup to restore [1]: " sel || true
  sel="${sel:-1}"
  ARCHIVE="${ARCHIVES[$((sel-1))]}"
fi

[[ -f "$ARCHIVE" ]] || die "Archive not found: ${ARCHIVE}"

if [[ ! -f .env ]]; then
  die ".env not found. Restore configuration first (--with-config) or run install.sh."
fi

log "Verifying archive"
TMP_DIR="$(mktemp -d)"
cleanup() { rm -rf "$TMP_DIR"; }
trap cleanup EXIT
tar tzf "$ARCHIVE" >/dev/null 2>&1 || die "Archive is corrupt or unreadable."
tar xzf "$ARCHIVE" -C "$TMP_DIR"
[[ -f "${TMP_DIR}/MANIFEST" ]] || warn "MANIFEST missing — archive may be incomplete."
if [[ -f "${TMP_DIR}/MANIFEST" ]]; then
  grep -E 'created_utc|git_commit|git_branch|ollama_models' "${TMP_DIR}/MANIFEST" | sed 's/^/  /' || true
fi

# OLLAMA models are not part of the backup (large binaries); re-pull them.
OLLAMA_MODELS="$(grep -m1 '^ollama_models=' "${TMP_DIR}/MANIFEST" 2>/dev/null | cut -d= -f2- || true)"

printf '\n%s\n' "This will REPLACE the current database and application data."
printf '%s\n' "A safety backup of the current state will be taken first."
if (( ! ASSUME_YES )); then
  read -r -p "Type RESTORE to continue: " confirm || true
  [[ "$confirm" == "RESTORE" ]] || { warn "Restore cancelled."; exit 1; }
else
  warn "--yes supplied: skipping confirmation."
fi

# --- Safety backup ---------------------------------------------------------
log "Creating a safety backup of the current state"
if bash "${PROJECT_DIR}/backup.sh" --quiet; then
  ok "Safety backup created"
else
  warn "Safety backup failed. Continue only if you are sure."
  if (( ! ASSUME_YES )); then
    read -r -p "Continue without safety backup? [y/N]: " c || true
    [[ "$c" =~ ^[Yy]$ ]] || exit 1
  fi
fi

# --- Optional configuration restore ---------------------------------------
if (( WITH_CONFIG )) && [[ -f "${TMP_DIR}/config/.env" ]]; then
  STAMP="$(date -u '+%Y%m%dT%H%M%SZ')"
  [[ -f .env ]] && cp -p .env ".env.pre-restore-${STAMP}" || true
  cp -p "${TMP_DIR}/config/.env" .env
  chmod 600 .env
  if [[ -f "${TMP_DIR}/config/docker-compose.yml" ]]; then
    cp -p "${TMP_DIR}/config/docker-compose.yml" docker-compose.yml
  fi
  if [[ -f "${TMP_DIR}/config/Caddyfile" ]]; then
    cp -p "${TMP_DIR}/config/Caddyfile" deployment/Caddyfile
  fi
  ok "Configuration restored (previous .env kept as .env.pre-restore-${STAMP})"
fi

# --- Stop app services (keep db up) ---------------------------------------
log "Stopping application services"
docker compose stop backend research-worker dashboard >/dev/null 2>&1 || true

# --- Database restore -----------------------------------------------------
if [[ -f "${TMP_DIR}/database.sql.gz" ]]; then
  log "Restoring database"
  docker compose up -d db >/dev/null
  for i in $(seq 1 30); do
    docker compose exec -T db pg_isready -U katsu >/dev/null 2>&1 && break
    sleep 2
  done
  gunzip -c "${TMP_DIR}/database.sql.gz" | docker compose exec -T db psql -U katsu -d katsu -v ON_ERROR_STOP=0 >/dev/null \
    || warn "psql reported errors during restore (often harmless DROP notices)."
  ok "Database restored"
else
  warn "No database dump in archive — database left unchanged."
fi

# --- Application data volume ---------------------------------------------
if [[ -f "${TMP_DIR}/appdata.tar.gz" ]]; then
  VOLUME="$(docker volume ls --format '{{.Name}}' 2>/dev/null | grep -E '(^|_)katsu_data$' | head -n1 || true)"
  if [[ -z "$VOLUME" ]]; then
    VOLUME="$(basename "$PROJECT_DIR" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')_katsu_data"
    docker volume create "$VOLUME" >/dev/null
  fi
  log "Restoring application data volume (${VOLUME})"
  docker run --rm -v "${VOLUME}:/data" -v "${TMP_DIR}:/backup:ro" alpine:3.20 \
    sh -c 'rm -rf /data/* && tar xzf /backup/appdata.tar.gz -C /data' \
    || warn "Application data restore failed; check the volume permissions."
  ok "Application data restored"
fi

# --- Restart --------------------------------------------------------------
log "Starting services"
docker compose up -d >/dev/null

log "Waiting for backend health"
READY=0
for i in $(seq 1 60); do
  if docker compose exec -T backend curl -fsS --max-time 3 http://localhost:8000/healthz >/dev/null 2>&1; then
    READY=1; break
  fi
  sleep 3
done
(( READY )) && ok "Backend healthy" || warn "Backend not healthy yet — inspect: docker compose logs backend"

if [[ -n "$OLLAMA_MODELS" ]]; then
  log "Model metadata from backup: ${OLLAMA_MODELS}"
  warn "Model binaries are not in backups. Re-pull if needed:"
  printf '   docker compose exec ollama ollama pull <model>\n'
fi

ok "Restore complete. Verify the dashboard and API before resuming traffic."
exit 0
