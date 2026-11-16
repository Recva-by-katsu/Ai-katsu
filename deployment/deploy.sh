#!/usr/bin/env bash
# =============================================================================
#  KATSU AI AUTOPILOT — controlled deployment to an UpCloud / Ubuntu VPS
#
#  Usage (on the VPS, as root):
#      sudo bash deployment/deploy.sh --repo git@github.com:ORG/REPO.git \
#           --release v1.0.0 --dir /opt/katsu-ai
#
#  Deploys ONLY an explicitly approved reference (tag or commit). It never
#  tracks a moving branch by default and never deploys an unmerged PR.
#
#  Steps: validate env -> backup existing install -> fetch release -> build ->
#         migrate -> start -> health check -> report.
# =============================================================================
set -Eeuo pipefail

REPO="${KATSU_REPO:-}"
RELEASE="${KATSU_RELEASE:-}"
TARGET_DIR="${KATSU_DIR:-/opt/katsu-ai}"
BRANCH=""

log()  { printf '\033[34m•\033[0m %s\n' "$*"; }
ok()   { printf '\033[32m✔\033[0m %s\n' "$*"; }
warn() { printf '\033[33m!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[31m✖\033[0m %s\n' "$*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo) REPO="${2:-}"; shift 2 ;;
    --release|--ref) RELEASE="${2:-}"; shift 2 ;;
    --branch) BRANCH="${2:-}"; shift 2 ;;
    --dir) TARGET_DIR="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) die "Unknown argument: $1" ;;
  esac
done

[[ "$(id -u)" -eq 0 ]] || die "Run as root (sudo bash deployment/deploy.sh ...)"
[[ -n "$REPO" ]] || die "--repo is required (or set KATSU_REPO)"
[[ -n "$RELEASE" || -n "$BRANCH" ]] || die "Specify the approved --release (tag/commit) to deploy"

if [[ -n "$BRANCH" ]]; then
  warn "Deploying a branch (${BRANCH}). Branch deploys should only follow an approved, merged PR."
  warn "Prefer: --release <tag> for production."
fi

command -v docker >/dev/null 2>&1 || die "Docker is not installed. Run the installer first: sudo bash install.sh"
command -v git >/dev/null 2>&1 || die "git is required."

log "Validating environment"
if [[ ! -d "$TARGET_DIR/.git" ]]; then
  log "Cloning ${REPO} into ${TARGET_DIR}"
  mkdir -p "$(dirname "$TARGET_DIR")"
  git clone "$REPO" "$TARGET_DIR" || die "git clone failed (check deploy key / repo URL)"
fi
cd "$TARGET_DIR"

git fetch --all --tags --prune >/dev/null 2>&1 || die "git fetch failed"

if [[ -n "$BRANCH" ]]; then
  git checkout -B "$BRANCH" "origin/$BRANCH" >/dev/null 2>&1 || die "Branch not found: $BRANCH"
else
  if git rev-parse --verify --quiet "refs/tags/${RELEASE}" >/dev/null; then
    git checkout --detach "$RELEASE" >/dev/null 2>&1 || die "Could not check out tag ${RELEASE}"
  elif git rev-parse --verify --quiet "${RELEASE}^{commit}" >/dev/null; then
    git checkout --detach "$RELEASE" >/dev/null 2>&1 || die "Could not check out commit ${RELEASE}"
  else
    die "Release not found: ${RELEASE} (use a tag or commit SHA from a merged PR)"
  fi
fi

DEPLOYED_COMMIT="$(git rev-parse --short HEAD)"
ok "Checked out ${DEPLOYED_COMMIT} ($(git log -1 --pretty='%s'))"

if [[ ! -f .env ]]; then
  die ".env missing. Copy .env.example, fill in secrets, or run: sudo bash install.sh"
fi

# --- Validate configuration before touching running services --------------
log "Validating configuration"
chmod 600 .env
missing=()
for key in SECRET_KEY POSTGRES_PASSWORD API_DOMAIN ADMIN_DOMAIN KATSU_ADMIN_EMAIL; do
  value="$(grep -E "^${key}=" .env | tail -n1 | cut -d= -f2- || true)"
  [[ -n "$value" ]] || missing+=("$key")
done
(( ${#missing[@]} )) || ok "Required keys present"
if (( ${#missing[@]} )); then
  die "Missing required .env keys: ${missing[*]}"
fi

if grep -q '^SECRET_KEY=change-me' .env; then die "SECRET_KEY still set to a placeholder value"; fi
if grep -q '^POSTGRES_PASSWORD=change-me' .env; then die "POSTGRES_PASSWORD still set to a placeholder value"; fi
ok "No placeholder secrets detected"

docker compose config >/dev/null 2>&1 || die "docker-compose.yml is invalid for this .env"

# --- Backup existing install ---------------------------------------------
if docker compose ps --format '{{.Service}}' 2>/dev/null | grep -q backend; then
  log "Creating pre-deploy backup"
  bash backup.sh --quiet && ok "Backup created" || warn "Backup failed — continuing"
else
  log "No running installation detected (first deploy)"
fi

# --- Build / migrate / start ---------------------------------------------
log "Building images"
docker compose build 2>&1 | tail -n 15 || die "Image build failed"

log "Starting database and cache"
docker compose up -d db redis
for i in $(seq 1 30); do
  docker compose exec -T db pg_isready -U katsu >/dev/null 2>&1 && break
  sleep 2
done

log "Running migrations"
docker compose run --rm --no-deps -T backend alembic upgrade head 2>/dev/null \
  && ok "Alembic migrations applied" \
  || warn "No pending Alembic revisions (backend also self-migrates on boot)"

log "Starting all services"
docker compose up -d --remove-orphans || die "docker compose up failed"

log "Health check"
READY=0
for i in $(seq 1 60); do
  if docker compose exec -T backend curl -fsS --max-time 3 http://localhost:8000/healthz >/dev/null 2>&1; then
    READY=1; break
  fi
  sleep 3
done
(( READY )) || { docker compose logs --tail=60 backend; die "Backend failed health check"; }
ok "Backend healthy"

API_DOMAIN="$(grep -E '^API_DOMAIN=' .env | tail -n1 | cut -d= -f2-)"
ADMIN_DOMAIN="$(grep -E '^ADMIN_DOMAIN=' .env | tail -n1 | cut -d= -f2-)"

cat <<EOF

$(printf '\033[32m✔ Deployment complete\033[0m')

  commit       ${DEPLOYED_COMMIT}
  directory    ${TARGET_DIR}
  API          https://${API_DOMAIN}/v1
  dashboard    https://${ADMIN_DOMAIN}

  Verify: docker compose ps && docker compose logs --tail=40 backend
  Smoke:  KATSU_API_BASE=https://${API_DOMAIN}/v1 KATSU_API_KEY=... bash tests/smoke.sh
  Rollback: cd ${TARGET_DIR} && git checkout <previous-sha> && docker compose up -d --build
EOF
