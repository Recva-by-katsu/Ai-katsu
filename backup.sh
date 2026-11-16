#!/usr/bin/env bash
# =============================================================================
#  KATSU AI AUTOPILOT — backup
#  Usage: sudo bash backup.sh [--quiet]
#  Creates one timestamped archive containing:
#    - PostgreSQL dump (users, keys, memory, knowledge metadata, usage, audit)
#    - uploaded documents / datasets volume
#    - configuration (.env, docker-compose.yml, Caddyfile) — mode 600
#  Never prints secret values.
# =============================================================================
set -Eeuo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

QUIET=0
if [[ "${1:-}" == "--quiet" ]]; then QUIET=1; fi

log()  { (( QUIET )) || printf '• %s\n' "$*"; }
ok()   { (( QUIET )) || printf '✔ %s\n' "$*"; }
warn() { printf '! %s\n' "$*" >&2; }
die()  { printf '✖ %s\n' "$*" >&2; exit 1; }

[[ "$(id -u)" -eq 0 ]] || die "Run with sudo: sudo bash backup.sh"
[[ -f .env ]] || die ".env not found — is KATSU AI installed in ${PROJECT_DIR}?"
command -v docker >/dev/null 2>&1 || die "Docker not available."

# Load non-secret settings only.
env_get() { grep -E "^${1}=" .env 2>/dev/null | tail -n1 | cut -d= -f2- || true; }
BACKUP_DIR="$(env_get BACKUP_DIR)"; BACKUP_DIR="${BACKUP_DIR:-${PROJECT_DIR}/backups}"
BACKUP_RETENTION_DAYS="$(env_get BACKUP_RETENTION_DAYS)"; BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-7}"
BACKUP_REMOTE="$(env_get BACKUP_REMOTE)"

[[ "$BACKUP_DIR" == /* ]] || BACKUP_DIR="${PROJECT_DIR}/${BACKUP_DIR#./}"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

STAMP="$(date -u '+%Y%m%dT%H%M%SZ')"
WORK_DIR="$(mktemp -d)"
ARCHIVE="${BACKUP_DIR}/katsu-backup-${STAMP}.tar.gz"
cleanup() { rm -rf "$WORK_DIR"; }
trap cleanup EXIT

log "Creating backup ${STAMP}"

compose_running() { docker compose ps --status running --format '{{.Service}}' 2>/dev/null | grep -qx "$1"; }

# --- 1. Database -----------------------------------------------------------
if compose_running db; then
  log "Dumping PostgreSQL (pgvector included)"
  docker compose exec -T db pg_dump -U katsu -d katsu --clean --if-exists --no-owner \
    | gzip -9 >"${WORK_DIR}/database.sql.gz" || die "Database dump failed."
  ok "Database dump: $(du -h "${WORK_DIR}/database.sql.gz" | cut -f1)"
else
  warn "db container is not running — database backup SKIPPED."
  : >"${WORK_DIR}/DATABASE_BACKUP_MISSING"
fi

# --- 2. Application data volume (uploads, datasets, artifacts) -------------
PROJECT_NAME="$(basename "$PROJECT_DIR" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')"
VOLUME="$(docker volume ls -q --filter "label=com.docker.compose.project=${PROJECT_NAME}" 2>/dev/null | grep -E '(^|_)katsu_data$' | head -n1 || true)"
[[ -n "$VOLUME" ]] || VOLUME="$(docker volume ls --format '{{.Name}}' 2>/dev/null | grep -E '(^|_)katsu_data$' | head -n1 || true)"
if [[ -n "$VOLUME" ]]; then
  log "Archiving application data volume (${VOLUME})"
  docker run --rm -v "${VOLUME}:/data:ro" -v "${WORK_DIR}:/backup" alpine:3.20 \
    tar czf /backup/appdata.tar.gz -C /data . >/dev/null 2>&1 \
    || warn "Could not archive data volume; documents stored in the DB are still backed up."
  if [[ -f "${WORK_DIR}/appdata.tar.gz" ]]; then ok "Application data archived"; fi
else
  warn "No katsu_data volume found — skipping application data archive."
fi

# --- 3. Configuration ------------------------------------------------------
log "Archiving configuration"
mkdir -p "${WORK_DIR}/config"
cp -p .env "${WORK_DIR}/config/.env" 2>/dev/null || warn ".env missing"
cp -p docker-compose.yml "${WORK_DIR}/config/" 2>/dev/null || true
cp -p deployment/Caddyfile "${WORK_DIR}/config/Caddyfile" 2>/dev/null || true
[[ -f .initial-api-key ]] && cp -p .initial-api-key "${WORK_DIR}/config/" 2>/dev/null || true
chmod -R go-rwx "${WORK_DIR}/config"

{
  printf 'katsu_backup_version=1\n'
  printf 'created_utc=%s\n' "$STAMP"
  printf 'hostname=%s\n' "$(hostname)"
  printf 'git_commit=%s\n' "$(git -C "$PROJECT_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)"
  printf 'git_branch=%s\n' "$(git -C "$PROJECT_DIR" rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"
  printf 'app_version=%s\n' "$(grep -m1 'version' backend/app/main.py 2>/dev/null | tr -d ' ,"' || echo unknown)"
  printf 'ollama_models=%s\n' "$(docker compose exec -T ollama ollama list 2>/dev/null | awk 'NR>1 {printf "%s;", $1}' || true)"
} >"${WORK_DIR}/MANIFEST"

# --- 4. Pack ---------------------------------------------------------------
log "Packing archive"
tar czf "$ARCHIVE" -C "$WORK_DIR" . || die "Failed to create archive."
chmod 600 "$ARCHIVE"
ok "Backup written: ${ARCHIVE} ($(du -h "$ARCHIVE" | cut -f1))"

# --- 5. Remote copy (optional) --------------------------------------------
if [[ -n "$BACKUP_REMOTE" ]]; then
  log "Copying to remote target"
  if command -v rsync >/dev/null 2>&1 && rsync -a --timeout=60 "$ARCHIVE" "$BACKUP_REMOTE" 2>/dev/null; then
    ok "Remote copy complete"
  else
    warn "Remote backup failed (${BACKUP_REMOTE}). Local backup is intact."
  fi
fi

# --- 6. Retention (deletes only old archives matching our pattern) ---------
if [[ "$BACKUP_RETENTION_DAYS" =~ ^[0-9]+$ ]] && (( BACKUP_RETENTION_DAYS > 0 )); then
  DELETED=0
  while IFS= read -r old; do
    [[ -n "$old" ]] || continue
    if rm -f "$old"; then DELETED=$((DELETED+1)); fi
  done < <(find "$BACKUP_DIR" -maxdepth 1 -name 'katsu-backup-*.tar.gz' -type f -mtime "+${BACKUP_RETENTION_DAYS}" 2>/dev/null)
  if (( DELETED > 0 )); then
    ok "Pruned ${DELETED} backup(s) older than ${BACKUP_RETENTION_DAYS} days"
  fi
fi

(( QUIET )) || printf '\nRestore with: sudo bash restore.sh %s\n' "$ARCHIVE"
exit 0
