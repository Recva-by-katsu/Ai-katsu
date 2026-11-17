#!/usr/bin/env bash
# =============================================================================
#  KATSU AI AUTOPILOT — uninstall
#  Usage: sudo bash uninstall.sh [--purge] [--yes]
#
#  Default behaviour (SAFE): stop and remove containers + network, KEEP all
#  volumes (database, memory, documents, models) and configuration.
#  --purge additionally deletes Docker volumes, backups and .env after a
#  second explicit confirmation. Nothing is ever deleted silently.
# =============================================================================
set -Eeuo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

PURGE=0
ASSUME_YES=0
for arg in "$@"; do
  case "$arg" in
    --purge) PURGE=1 ;;
    --yes|-y) ASSUME_YES=1 ;;
    -h|--help) printf 'Usage: sudo bash uninstall.sh [--purge] [--yes]\n'; exit 0 ;;
    *) printf 'Unknown argument: %s\n' "$arg" >&2; exit 2 ;;
  esac
done

log()  { printf '• %s\n' "$*"; }
ok()   { printf '✔ %s\n' "$*"; }
warn() { printf '! %s\n' "$*" >&2; }
die()  { printf '✖ %s\n' "$*" >&2; exit 1; }

[[ "$(id -u)" -eq 0 ]] || die "Run with sudo: sudo bash uninstall.sh"
command -v docker >/dev/null 2>&1 || die "Docker not available."

printf '\n%sKATSU AI Autopilot uninstall%s\n\n' "$(tput bold 2>/dev/null || true)" "$(tput sgr0 2>/dev/null || true)"

if (( PURGE )); then
  cat <<'EOF'
DANGER: --purge permanently deletes:
  - PostgreSQL volume (users, API keys, memory, knowledge, usage, audit)
  - uploaded documents and datasets
  - downloaded Ollama models
  - backup archives and configuration (.env)

This cannot be undone.
EOF
  if (( ! ASSUME_YES )); then
    read -r -p "Type PURGE to permanently delete all KATSU data: " c1 || true
    [[ "$c1" == "PURGE" ]] || { warn "Purge cancelled."; exit 1; }
    read -r -p "Final confirmation — type DELETE EVERYTHING: " c2 || true
    [[ "$c2" == "DELETE EVERYTHING" ]] || { warn "Purge cancelled."; exit 1; }
  else
    warn "--yes supplied with --purge: skipping confirmations."
  fi
else
  cat <<'EOF'
Containers and the Docker network will be removed.
Volumes, backups, .env and source code are KEPT.
You can reinstall later with: sudo bash install.sh
EOF
  if (( ! ASSUME_YES )); then
    read -r -p "Continue? [y/N]: " c || true
    [[ "$c" =~ ^[Yy]$ ]] || { warn "Uninstall cancelled."; exit 1; }
  fi
fi

# Offer a final backup unless purging everything.
if (( ! PURGE )); then
  if [[ -f backup.sh ]] && { (( ASSUME_YES )) || read -r -p "Create a backup before removing containers? [Y/n]: " b || true; [[ ! "${b:-Y}" =~ ^[Nn]$ ]]; }; then
    bash backup.sh --quiet && ok "Backup created" || warn "Backup failed — continuing uninstall."
  fi
fi

log "Removing cron entry"
rm -f /etc/cron.d/katsu-backup || true

log "Stopping and removing containers"
docker compose down --remove-orphans >/dev/null 2>&1 || warn "docker compose down reported errors (containers may already be gone)."
ok "Containers removed"

if (( PURGE )); then
  log "Removing Docker volumes"
  PROJECT_NAME="$(basename "$PROJECT_DIR" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')"
  # Scope deletion to this compose project via Docker labels (never touch
  # volumes that belong to other stacks on the same host).
  mapfile -t VOLUMES < <(docker volume ls -q --filter "label=com.docker.compose.project=${PROJECT_NAME}" 2>/dev/null)
  if (( ${#VOLUMES[@]} == 0 )); then
    warn "No labelled volumes found for project '${PROJECT_NAME}'."
    if (( ! ASSUME_YES )); then
      read -r -p "Try matching volumes by name pattern (*katsu*) instead? [y/N]: " vm || true
      if [[ "$vm" =~ ^[Yy]$ ]]; then
        mapfile -t VOLUMES < <(docker volume ls -q | grep -E '(^|_)katsu_' || true)
      fi
    fi
  fi
  for vol in "${VOLUMES[@]}"; do
    [[ -n "$vol" ]] || continue
    docker volume rm "$vol" >/dev/null 2>&1 && ok "Removed volume ${vol}" || warn "Could not remove volume ${vol}"
  done

  BACKUP_DIR="$(grep -E '^BACKUP_DIR=' .env 2>/dev/null | tail -n1 | cut -d= -f2-)"
  BACKUP_DIR="${BACKUP_DIR:-${PROJECT_DIR}/backups}"
  [[ "$BACKUP_DIR" == /* ]] || BACKUP_DIR="${PROJECT_DIR}/${BACKUP_DIR#./}"
  # Only delete archives this stack created: BACKUP_DIR may be any directory
  # (even a shared one), so a blanket `rm -rf *` could destroy unrelated data.
  if [[ -d "$BACKUP_DIR" ]]; then
    log "Removing KATSU backup archives in ${BACKUP_DIR}"
    find "$BACKUP_DIR" -maxdepth 1 -type f -name 'katsu-backup-*.tar.gz' -delete 2>/dev/null \
      || warn "Could not clear backup directory."
  fi

  log "Removing generated configuration"
  rm -f .env .initial-api-key
  ok "Configuration and secrets removed"

  warn "Docker Engine itself was installed by the installer and is left in place."
  warn "Models and images remain cached in Docker unless you run: docker system prune -a --volumes"
fi

printf '\n'
if (( PURGE )); then
  ok "KATSU AI Autopilot has been fully removed."
  printf 'The source repository in %s is untouched.\n' "$PROJECT_DIR"
else
  ok "KATSU AI Autopilot services removed; data preserved."
  printf 'Reinstall:  sudo bash install.sh\n'
  printf 'Full wipe:  sudo bash uninstall.sh --purge\n'
fi
exit 0
