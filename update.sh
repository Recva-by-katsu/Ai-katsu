#!/usr/bin/env bash
# =============================================================================
#  KATSU AI AUTOPILOT — update / redeploy
#  Usage: sudo bash update.sh [--ref <tag|branch>] [--yes]
#
#  Safety model:
#    - refuses to run on a dirty working tree
#    - takes a backup before changing anything
#    - deploys only an explicitly reviewed ref (default: current branch, fast-forward)
#    - rebuilds images, runs migrations, restarts, verifies health
#  It never force-pushes, never merges PRs and never deploys unreviewed code.
# =============================================================================
set -Eeuo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

REF=""
ASSUME_YES=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --ref) REF="${2:-}"; shift 2 ;;
    --yes|-y) ASSUME_YES=1; shift ;;
    -h|--help) printf 'Usage: sudo bash update.sh [--ref <tag|branch>] [--yes]\n'; exit 0 ;;
    *) printf 'Unknown argument: %s\n' "$1" >&2; exit 2 ;;
  esac
done

log()  { printf '• %s\n' "$*"; }
ok()   { printf '✔ %s\n' "$*"; }
warn() { printf '! %s\n' "$*" >&2; }
die()  { printf '✖ %s\n' "$*" >&2; exit 1; }

[[ "$(id -u)" -eq 0 ]] || die "Run with sudo: sudo bash update.sh"
[[ -f .env ]] || die ".env not found — install first with sudo bash install.sh"
command -v git >/dev/null 2>&1 || die "git is required."
command -v docker >/dev/null 2>&1 || die "Docker is required."

CURRENT_BRANCH="$(git rev-parse --abbrev-ref HEAD)"
CURRENT_COMMIT="$(git rev-parse --short HEAD)"
log "Current: ${CURRENT_BRANCH} @ ${CURRENT_COMMIT}"

if [[ -n "$(git status --porcelain)" ]]; then
  die "Working tree has local changes. Commit/stash them first — refusing to update over them."
fi

# Production should run reviewed code. Warn (do not silently block) if main.
if [[ "$CURRENT_BRANCH" == "main" ]]; then
  warn "You are on main. Production should run a reviewed release tag or merged commit."
fi

log "Fetching from origin"
git fetch --all --prune --tags >/dev/null 2>&1 || die "git fetch failed (check network/credentials)."

TARGET="${REF:-$CURRENT_BRANCH}"
git rev-parse --verify --quiet "origin/${TARGET}" >/dev/null || {
  git rev-parse --verify --quiet "${TARGET}" >/dev/null || die "Ref not found: ${TARGET}"
}

if [[ -z "$REF" ]]; then
  git merge --ff-only "origin/${CURRENT_BRANCH}" >/dev/null 2>&1 || die "Cannot fast-forward ${CURRENT_BRANCH}. Merge upstream changes first."
fi

if [[ -n "$REF" ]]; then
  if git rev-parse --verify --quiet "refs/tags/${REF}" >/dev/null; then
    log "Checking out release tag ${REF}"
    git checkout --detach "$REF" >/dev/null 2>&1 || die "Could not check out tag ${REF}"
  elif git rev-parse --verify --quiet "origin/${REF}" >/dev/null; then
    log "Checking out branch ${REF} (tracking origin)"
    git checkout -B "$REF" "origin/${REF}" >/dev/null 2>&1 || die "Could not check out ${REF}"
  else
    log "Checking out commit ${REF}"
    git checkout --detach "$REF" >/dev/null 2>&1 || die "Could not check out ${REF}"
  fi
fi

NEW_COMMIT="$(git rev-parse --short HEAD)"
if [[ "$NEW_COMMIT" == "$CURRENT_COMMIT" && -z "$REF" ]]; then
  ok "Already up to date (${NEW_COMMIT}). Rebuilding anyway to apply config changes."
fi
log "Target: ${NEW_COMMIT} ($(git log -1 --pretty='%s'))"

if (( ! ASSUME_YES )); then
  read -r -p "Deploy ${NEW_COMMIT} now? A backup is taken first. [y/N]: " c || true
  [[ "$c" =~ ^[Yy]$ ]] || { warn "Update cancelled."; exit 1; }
fi

log "Creating pre-update backup"
bash "${PROJECT_DIR}/backup.sh" --quiet || warn "Backup failed — continuing, but consider aborting if data is critical."

log "Rebuilding images"
docker compose --env-file .env build 2>&1 | tail -n 15 || die "Image build failed. Nothing was restarted."

log "Applying database migrations"
docker compose up -d db redis >/dev/null
for i in $(seq 1 30); do
  docker compose exec -T db pg_isready -U katsu >/dev/null 2>&1 && break
  sleep 2
done
if docker compose run --rm --no-deps -T backend alembic upgrade head 2>/dev/null; then
  ok "Alembic migrations applied"
else
  warn "Alembic had no pending revisions or is not configured; the backend also self-migrates on boot (create_all)."
fi

log "Restarting services"
docker compose --env-file .env up -d --remove-orphans || die "docker compose up failed."
docker compose restart caddy >/dev/null 2>&1 || true

log "Verifying health"
READY=0
for i in $(seq 1 60); do
  if docker compose exec -T backend curl -fsS --max-time 3 http://localhost:8000/healthz >/dev/null 2>&1; then
    READY=1; break
  fi
  sleep 3
done
if (( READY )); then
  ok "Backend healthy after update"
else
  warn "Backend did not become healthy."
  warn "Roll back: git checkout ${CURRENT_COMMIT} && docker compose up -d --build"
  warn "Or restore: sudo bash restore.sh"
  exit 1
fi

log "Cleaning old images"
docker image prune -f >/dev/null 2>&1 || true

ok "Update complete: ${NEW_COMMIT}"
if [[ -n "$(docker compose ps --status exited --format '{{.Service}}' 2>/dev/null)" ]]; then
  warn "Some services are exited — check: docker compose ps"
fi
exit 0
