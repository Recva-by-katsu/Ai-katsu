#!/usr/bin/env bash
# =============================================================================
#  KATSU AI AUTOPILOT — one-command interactive installer
#  Usage:  sudo bash install.sh            (interactive wizard)
#          sudo bash install.sh --yes      (accept defaults / reuse .env)
#          sudo bash install.sh --help
# =============================================================================
set -Eeuo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PROJECT_DIR
cd "$PROJECT_DIR"

NON_INTERACTIVE=0
for arg in "$@"; do
  case "$arg" in
    -y|--yes|--non-interactive) NON_INTERACTIVE=1 ;;
    -h|--help)
      cat <<'EOF'
KATSU AI Autopilot installer

  sudo bash install.sh            Interactive wizard (recommended)
  sudo bash install.sh --yes      Non-interactive, reuse .env / defaults
  sudo bash install.sh --help     This help

Environment overrides (non-interactive): API_DOMAIN, ADMIN_DOMAIN,
CONTACT_EMAIL, KATSU_ADMIN_EMAIL, KATSU_ADMIN_PASSWORD, OLLAMA_DEFAULT_MODEL,
RESEARCH_ENABLED, RESEARCH_INTERVAL_HOURS, BACKUP_DIR, ...

Idempotent: re-running never deletes the database, memory, documents or
existing credentials.
EOF
      exit 0 ;;
    *) printf 'Unknown argument: %s (try --help)\n' "$arg" >&2; exit 2 ;;
  esac
done

# ---------------------------------------------------------------------------
# Bootstrap helpers
# ---------------------------------------------------------------------------
if [[ "$(id -u)" -ne 0 ]]; then
  printf 'Please run with sudo: sudo bash install.sh\n' >&2
  exit 1
fi

KATSU_LOG_FILE="${KATSU_LOG_FILE:-/var/log/katsu-install.log}"
if ! touch "$KATSU_LOG_FILE" 2>/dev/null; then
  KATSU_LOG_FILE="/tmp/katsu-install.log"
  touch "$KATSU_LOG_FILE" 2>/dev/null || true
fi
export KATSU_LOG_FILE
chmod 600 "$KATSU_LOG_FILE" 2>/dev/null || true

# shellcheck source=installer/common.sh
source "$PROJECT_DIR/installer/common.sh"
# shellcheck source=installer/cloudflare.sh
source "$PROJECT_DIR/installer/cloudflare.sh"
# shellcheck source=installer/wizard.sh
source "$PROJECT_DIR/installer/wizard.sh"

on_error() {
  local code=$?
  err "Installer failed at line ${BASH_LINENO[0]} (exit ${code})."
  err "Log: ${KATSU_LOG_FILE}"
  err "Fix the issue and re-run: sudo bash install.sh — data already created is preserved."
  exit "$code"
}
trap on_error ERR

printf '\n%s\n' "${C_BOLD}${C_CYAN}=============================================================="
printf '  KATSU AI AUTOPILOT — Hybrid AI Infrastructure Installer\n'
printf '  Self-hosted · OpenAI-compatible · CPU-only friendly\n'
printf '%s\n\n' "==============================================================${C_RESET}"

_log INFO "Installer started (non_interactive=${NON_INTERACTIVE})"

# ---------------------------------------------------------------------------
# 0. Detect system and existing install
# ---------------------------------------------------------------------------
detect_os
detect_resources
check_requirements

ENV_FILE="$PROJECT_DIR/.env"
EXISTING_CONFIG=0
if [[ -f "$ENV_FILE" ]]; then
  EXISTING_CONFIG=1
  success "Existing configuration found — running in update-safe mode"
fi

# Seed defaults from existing .env, then overwritten env vars, then wizard.
load_defaults() {
  local key="$1" fallback="${2:-}"
  local from_file
  from_file="$(env_get "$ENV_FILE" "$key")"
  printf '%s' "${from_file:-$fallback}"
}

API_DOMAIN="${API_DOMAIN:-$(load_defaults API_DOMAIN ai-api.example.com)}"
ADMIN_DOMAIN="${ADMIN_DOMAIN:-$(load_defaults ADMIN_DOMAIN ai-admin.example.com)}"
CONTACT_EMAIL="${CONTACT_EMAIL:-$(load_defaults CONTACT_EMAIL "admin@${API_DOMAIN#*.}")}"
KATSU_ADMIN_EMAIL="${KATSU_ADMIN_EMAIL:-$(load_defaults KATSU_ADMIN_EMAIL "admin@${API_DOMAIN#*.}")}"
KATSU_ADMIN_PASSWORD="${KATSU_ADMIN_PASSWORD:-$(load_defaults KATSU_ADMIN_PASSWORD '')}"
DNS_PROVIDER="${DNS_PROVIDER:-$(load_defaults DNS_PROVIDER manual)}"
ENABLE_LOCAL="${ENABLE_LOCAL:-$(load_defaults ENABLE_LOCAL true)}"
ENABLE_EXTERNAL="${ENABLE_EXTERNAL:-$(load_defaults ENABLE_EXTERNAL false)}"
OLLAMA_DEFAULT_MODEL="${OLLAMA_DEFAULT_MODEL:-$(load_defaults OLLAMA_DEFAULT_MODEL qwen2.5:1.5b)}"
ROUTER_DEFAULT="${ROUTER_DEFAULT:-$(load_defaults ROUTER_DEFAULT hybrid)}"
ROUTER_FALLBACK="${ROUTER_FALLBACK:-$(load_defaults ROUTER_FALLBACK true)}"
RESEARCH_ENABLED="${RESEARCH_ENABLED:-$(load_defaults RESEARCH_ENABLED false)}"
RESEARCH_INTERVAL_HOURS="${RESEARCH_INTERVAL_HOURS:-$(load_defaults RESEARCH_INTERVAL_HOURS 6)}"
RESEARCH_REQUIRE_APPROVAL="${RESEARCH_REQUIRE_APPROVAL:-$(load_defaults RESEARCH_REQUIRE_APPROVAL true)}"
TELEGRAM_BOT_TOKEN="${TELEGRAM_BOT_TOKEN:-$(load_defaults TELEGRAM_BOT_TOKEN '')}"
TELEGRAM_WEBHOOK_SECRET="${TELEGRAM_WEBHOOK_SECRET:-$(load_defaults TELEGRAM_WEBHOOK_SECRET '')}"
WHATSAPP_ACCESS_TOKEN="${WHATSAPP_ACCESS_TOKEN:-$(load_defaults WHATSAPP_ACCESS_TOKEN '')}"
WHATSAPP_PHONE_NUMBER_ID="${WHATSAPP_PHONE_NUMBER_ID:-$(load_defaults WHATSAPP_PHONE_NUMBER_ID '')}"
WHATSAPP_VERIFY_TOKEN="${WHATSAPP_VERIFY_TOKEN:-$(load_defaults WHATSAPP_VERIFY_TOKEN '')}"
BACKUP_DIR="${BACKUP_DIR:-$(load_defaults BACKUP_DIR "${PROJECT_DIR}/backups")}"
BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-$(load_defaults BACKUP_RETENTION_DAYS 7)}"
BACKUP_ENABLE_CRON="${BACKUP_ENABLE_CRON:-false}"
BACKUP_REMOTE="${BACKUP_REMOTE:-$(load_defaults BACKUP_REMOTE '')}"
CF_TOKEN_SAVED=""

wizard_intro
wizard_domain
wizard_admin
wizard_ai
wizard_learning
wizard_integrations
wizard_backup

# A stack with no inference backend cannot answer /chat/completions at all.
if [[ "$ENABLE_LOCAL" != "true" && "$ENABLE_EXTERNAL" != "true" ]]; then
  warn "No inference backend enabled — /chat/completions will return an error until you add a provider."
  if [[ "${NON_INTERACTIVE}" != "1" ]] && ask_yn "Enable local AI now (recommended)?" "y"; then
    ENABLE_LOCAL="true"
    OLLAMA_DEFAULT_MODEL="${OLLAMA_DEFAULT_MODEL:-qwen2.5:1.5b}"
  fi
fi
# "external" routing without any external provider would fail every request.
if [[ "$ROUTER_DEFAULT" == "external" && "$ENABLE_EXTERNAL" != "true" ]]; then
  warn "Routing policy 'external' needs external providers; using 'hybrid' instead."
  ROUTER_DEFAULT="hybrid"
fi

# .env is a simple KEY=VALUE file: reject values that would break parsing.
if [[ "${KATSU_ADMIN_PASSWORD}" =~ [[:space:]\"\'\\] ]]; then
  die "Admin password must not contain spaces, quotes or backslashes. Re-run with a different password."
fi
for v in "$API_DOMAIN" "$ADMIN_DOMAIN" "$CONTACT_EMAIL"; do
  [[ -n "$v" ]] || die "Domain configuration is incomplete."
done
# Two Caddy site blocks cannot share one address: caddy would refuse to start and
# the whole stack would be unreachable. Fail early with a clear message.
if [[ "$API_DOMAIN" == "$ADMIN_DOMAIN" ]]; then
  die "API_DOMAIN and ADMIN_DOMAIN must be different domains (got '${API_DOMAIN}' twice). Use e.g. dash-${API_DOMAIN} for the dashboard."
fi
for v in "$BACKUP_DIR" "$BACKUP_REMOTE"; do
  if [[ "$v" =~ [[:space:]] ]]; then
    die "Backup paths must not contain spaces (got: ${v}). Re-run with a simpler path."
  fi
done
if ! [[ "$BACKUP_RETENTION_DAYS" =~ ^[0-9]+$ ]]; then
  warn "Invalid backup retention '${BACKUP_RETENTION_DAYS}' — using 7 days."
  BACKUP_RETENTION_DAYS=7
fi

# ---------------------------------------------------------------------------
# 1. Install system dependencies + Docker
# ---------------------------------------------------------------------------
ensure_packages
install_docker
configure_firewall

# ---------------------------------------------------------------------------
# 2. Write .env (preserve existing secrets)
# ---------------------------------------------------------------------------
step "Writing environment configuration"

if [[ ! -f "$ENV_FILE" ]]; then
  install -m 600 /dev/null "$ENV_FILE"
  {
    printf '# KATSU AI Autopilot — generated by install.sh on %s\n' "$(date -u '+%Y-%m-%d %H:%M:%SZ')"
    printf '# Root-only file. Never commit this to GitHub.\n\n'
  } >>"$ENV_FILE"
fi
chmod 600 "$ENV_FILE"

# Preserve generated secrets across re-runs.
SECRET_KEY="$(env_get "$ENV_FILE" SECRET_KEY)"
[[ -n "$SECRET_KEY" ]] || SECRET_KEY="$(gen_secret 32)"
POSTGRES_PASSWORD="$(env_get "$ENV_FILE" POSTGRES_PASSWORD)"
[[ -n "$POSTGRES_PASSWORD" ]] || POSTGRES_PASSWORD="$(gen_secret 24)"
SANDBOX_TOKEN="$(env_get "$ENV_FILE" SANDBOX_TOKEN)"
[[ -n "$SANDBOX_TOKEN" ]] || SANDBOX_TOKEN="$(gen_secret 32)"

write_env() {
  env_set "$ENV_FILE" "$1" "$2"
}
write_env APP_ENV prod
write_env SECRET_KEY "$SECRET_KEY"
write_env POSTGRES_PASSWORD "$POSTGRES_PASSWORD"
write_env DATABASE_URL "postgresql+psycopg://katsu:${POSTGRES_PASSWORD}@db:5432/katsu"
write_env REDIS_URL "redis://redis:6379/0"
write_env API_DOMAIN "$API_DOMAIN"
write_env ADMIN_DOMAIN "$ADMIN_DOMAIN"
write_env CONTACT_EMAIL "$CONTACT_EMAIL"
write_env KATSU_ADMIN_EMAIL "$KATSU_ADMIN_EMAIL"
write_env KATSU_ADMIN_PASSWORD "$KATSU_ADMIN_PASSWORD"
write_env ENABLE_LOCAL "$ENABLE_LOCAL"
write_env ENABLE_EXTERNAL "$ENABLE_EXTERNAL"
write_env OLLAMA_BASE_URL "http://ollama:11434"
write_env OLLAMA_DEFAULT_MODEL "$OLLAMA_DEFAULT_MODEL"
write_env OLLAMA_VISION_MODEL "${OLLAMA_VISION_MODEL:-qwen2.5vl:3b}"
write_env VISION_MAX_IMAGE_MB "10"
write_env SANDBOX_TOKEN "$SANDBOX_TOKEN"
write_env SANDBOX_ENABLED true
write_env SANDBOX_REQUIRE_APPROVAL true
write_env SANDBOX_MAX_COMMANDS_PER_DAY 60
write_env SANDBOX_AUTO_APPROVE true
write_env BUILD_ENABLED true
write_env BUILD_USE_LLM true
write_env BUILD_MAX_STEPS 12
write_env BUILD_STEP_TIMEOUT 300
write_env BUILD_DAILY_LIMIT 5
write_env BUILD_MAX_ZIP_MB 50
write_env OLLAMA_TIMEOUT 180
write_env OLLAMA_MAX_CONCURRENT 2
write_env OLLAMA_CONTEXT_LENGTH 4096
write_env ROUTER_DEFAULT "$ROUTER_DEFAULT"
write_env ROUTER_FALLBACK "$ROUTER_FALLBACK"
write_env EMBEDDING_DIM 384
write_env RAG_CHUNK_SIZE 1000
write_env RAG_TOP_K 5
write_env RESEARCH_ENABLED "$RESEARCH_ENABLED"
write_env RESEARCH_INTERVAL_HOURS "$RESEARCH_INTERVAL_HOURS"
write_env RESEARCH_REQUIRE_APPROVAL "$RESEARCH_REQUIRE_APPROVAL"
write_env TELEGRAM_BOT_TOKEN "$TELEGRAM_BOT_TOKEN"
write_env TELEGRAM_WEBHOOK_SECRET "$TELEGRAM_WEBHOOK_SECRET"
write_env WHATSAPP_ACCESS_TOKEN "$WHATSAPP_ACCESS_TOKEN"
write_env WHATSAPP_PHONE_NUMBER_ID "$WHATSAPP_PHONE_NUMBER_ID"
write_env WHATSAPP_VERIFY_TOKEN "$WHATSAPP_VERIFY_TOKEN"
write_env BACKUP_DIR "$BACKUP_DIR"
write_env BACKUP_RETENTION_DAYS "$BACKUP_RETENTION_DAYS"
write_env BACKUP_REMOTE "$BACKUP_REMOTE"
write_env KATSU_DATA_DIR "/app/data"
write_env MEMORY_RETENTION_DAYS "90"
if [[ -n "$CF_TOKEN_SAVED" ]]; then
  write_env CLOUDFLARE_API_TOKEN "$CF_TOKEN_SAVED"
  write_env CLOUDFLARE_ZONE "${CLOUDFLARE_ZONE:-}"
fi

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
success "Configuration written to .env (mode 600, secrets preserved)"

# ---------------------------------------------------------------------------
# 3. Build images and start the stack
# ---------------------------------------------------------------------------
step "Building and starting KATSU AI services"
dim "First build can take 5–15 minutes on 4 vCPU."
docker compose --env-file "$ENV_FILE" build 2>&1 | tail -n 20 || die "Docker build failed. See ${KATSU_LOG_FILE}."
success "Images built"

dump_startup_diagnostics() {
  warn "Service startup failed — diagnostics below:"
  docker compose ps -a 2>&1 | tail -n 20 || true
  for svc in db backend redis; do
    printf '\n--- docker compose logs %s (last 50 lines) ---\n' "$svc"
    docker compose logs --tail=50 "$svc" 2>&1 || true
  done
  printf '\n--- hint ---\n'
  printf 'Full logs: docker compose logs --tail=200 db\n'
  printf 'Only if the database was never initialised successfully (corrupt volume or\n'
  printf 'a volume created with a different password), reset it and re-run:\n'
  printf '  docker compose down && docker volume rm %s_pgdata && sudo bash install.sh\n' \
    "$(basename "$PROJECT_DIR" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')"
}

ensure_database_bootstrap() {
  # A missing ./database/init.sql used to make Docker create a *directory* at
  # the bind-mount path, which aborted initdb ("Is a directory") and left the
  # db container unhealthy. Self-heal instead of failing.
  local dir="$PROJECT_DIR/database" file="$PROJECT_DIR/database/init.sql"
  # If the script was missing on an earlier run, Docker created a directory at
  # this path; remove it so PostgreSQL can read a real file again.
  if [[ -d "$file" ]]; then
    warn "database/init.sql is a leftover directory — removing it."
    rm -rf "$file"
  fi
  mkdir -p "$dir"
  if [[ ! -f "$file" ]]; then
    warn "database/init.sql was missing — recreating the pgvector bootstrap script."
    cat >"$file" <<'SQL'
-- KATSU AI Autopilot — PostgreSQL bootstrap script (auto-generated)
-- Idempotent: safe on a fresh volume and on an existing database.
CREATE EXTENSION IF NOT EXISTS vector;
SQL
  fi
}

step "Starting database and cache"
ensure_database_bootstrap
if ! docker compose --env-file "$ENV_FILE" up -d db redis; then
  dump_startup_diagnostics
  die "Database/cache failed to start."
fi

DB_READY=0
for i in $(seq 1 60); do
  db_health="$(docker compose ps --format '{{.Service}} {{.Health}}' 2>/dev/null | awk '$1=="db" {print $2}')"
  if [[ "$db_health" == "healthy" ]]; then DB_READY=1; break; fi
  db_state="$(docker compose ps -a --format '{{.Service}} {{.State}}' 2>/dev/null | awk '$1=="db" {print $2}')"
  if [[ "$db_state" == "exited" || "$db_state" == "dead" ]]; then break; fi
  sleep 2
done
if [[ "$DB_READY" != "1" ]]; then
  dump_startup_diagnostics
  die "PostgreSQL did not become healthy. Fix the cause above and re-run: sudo bash install.sh"
fi
success "PostgreSQL + pgvector ready"

step "Starting application services"
if ! docker compose --env-file "$ENV_FILE" up -d; then
  dump_startup_diagnostics
  die "Failed to start services."
fi
success "Services started"

# ---------------------------------------------------------------------------
# 4. Wait for backend health + database migrations
# ---------------------------------------------------------------------------
step "Waiting for backend and migrations"
BACKEND_READY=0
for i in $(seq 1 60); do
  if docker compose exec -T backend curl -fsS --max-time 3 http://localhost:8000/healthz >/dev/null 2>&1; then
    BACKEND_READY=1
    break
  fi
  sleep 3
done
if [[ "$BACKEND_READY" == "1" ]]; then
  success "Backend healthy"
else
  warn "Backend did not report healthy within 3 minutes."
  docker compose logs --tail=60 backend 2>&1 || true
  warn "Inspect logs: docker compose logs --tail=100 backend"
fi

# ---------------------------------------------------------------------------
# 5. Local model download (single model, CPU-friendly)
# ---------------------------------------------------------------------------
if [[ "$ENABLE_LOCAL" == "true" ]]; then
  step "Local AI model: ${OLLAMA_DEFAULT_MODEL}"
  OLLAMA_READY=0
  for i in $(seq 1 30); do
    if docker compose exec -T ollama ollama list >/dev/null 2>&1; then OLLAMA_READY=1; break; fi
    sleep 2
  done
  if [[ "$OLLAMA_READY" != "1" ]]; then
    warn "Ollama did not become ready in time. Start it and pull the model later:"
    warn "  docker compose up -d ollama && docker compose exec ollama ollama pull ${OLLAMA_DEFAULT_MODEL}"
  elif docker compose exec -T ollama ollama list 2>/dev/null | grep -q "${OLLAMA_DEFAULT_MODEL%%:*}"; then
    success "Model already present — skipping download"
  elif [[ "$NON_INTERACTIVE" == "1" ]] || ask_yn "Download ${OLLAMA_DEFAULT_MODEL} now (~1–2 GB)?" "y"; then
    info "Pulling ${OLLAMA_DEFAULT_MODEL} (this can take several minutes)..."
    if docker compose exec -T ollama ollama pull "$OLLAMA_DEFAULT_MODEL"; then
      success "Local model ready"
    else
      warn "Model pull failed. Retry later: docker compose exec ollama ollama pull ${OLLAMA_DEFAULT_MODEL}"
    fi
  else
    warn "Skipped model download. Pull later from Dashboard → Models."
  fi

  # Vision (images) is optional: a separate multimodal model is required.
  VISION_MODEL="${OLLAMA_VISION_MODEL:-qwen2.5vl:3b}"
  if docker compose exec -T ollama ollama list 2>/dev/null | grep -q "${VISION_MODEL%%:*}"; then
    success "Vision model already present (${VISION_MODEL})"
  elif [[ "$NON_INTERACTIVE" != "1" ]] && ask_yn "Also download the vision model ${VISION_MODEL} (~3 GB, for image input)?" "n"; then
    if docker compose exec -T ollama ollama pull "$VISION_MODEL"; then
      success "Vision model ready — send images with model=\"auto\""
    else
      warn "Vision model pull failed. Retry later: docker compose exec ollama ollama pull ${VISION_MODEL}"
    fi
  else
    dim "Skipped vision model. Image requests will fail until it is pulled (Dashboard → Models or ollama pull ${VISION_MODEL})."
  fi
else
  info "Local AI disabled — skipping model download"
fi

# ---------------------------------------------------------------------------
# 6. DNS verification + HTTPS note
# ---------------------------------------------------------------------------
step "Domain and HTTPS"
PUBLIC_IP="$(cf_public_ip 2>/dev/null || true)"
verify_dns_records "$API_DOMAIN" "$ADMIN_DOMAIN" "${PUBLIC_IP:-}" || true
dim "Caddy requests Let's Encrypt certificates automatically once DNS points here."
dim "Check status: docker compose logs caddy | tail -n 30"

# ---------------------------------------------------------------------------
# 7. Initial API key (root-only, shown once)
# ---------------------------------------------------------------------------
step "Generating initial API key"
KEY_FILE="$PROJECT_DIR/.initial-api-key"
INITIAL_KEY=""
KEY_CREATED=0
if [[ -f "$KEY_FILE" && -s "$KEY_FILE" ]]; then
  success "Existing initial API key preserved at ${KEY_FILE} (mode 600)"
  dim "If you rotated or lost it, create a new one in Dashboard → API Keys."
else
  set +e
  # Credentials come from the container environment (.env); never pass them as
  # extra argv entries, which would be visible in the host process list.
  INITIAL_KEY="$(docker compose exec -T backend python - <<'PY' 2>/dev/null
import json, os, urllib.request

base = "http://localhost:8000/v1"

def call(path, data, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, data=json.dumps(data).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)

token = call("/auth/login", {
    "email": os.environ["KATSU_ADMIN_EMAIL"],
    "password": os.environ["KATSU_ADMIN_PASSWORD"],
})["access_token"]
created = call("/api-keys", {
    "name": "initial-admin-key",
    "daily_limit": 5000,
    "monthly_limit": 100000,
}, token)
print(created["raw_key"])
PY
)"
  key_status=$?
  set -e
  if [[ $key_status -eq 0 && "$INITIAL_KEY" =~ ^sk-katsu-[A-Za-z0-9_-]+$ ]]; then
    ( umask 077; printf '%s\n' "$INITIAL_KEY" >"$KEY_FILE" )
    chmod 600 "$KEY_FILE"
    KEY_CREATED=1
    success "Initial API key created and saved to ${KEY_FILE}"
  else
    INITIAL_KEY=""
    warn "Could not create an initial API key automatically."
    warn "Log in to the dashboard and create one under API Keys."
  fi
fi

# ---------------------------------------------------------------------------
# 8. Backup schedule
# ---------------------------------------------------------------------------
if [[ "$BACKUP_ENABLE_CRON" == "true" ]]; then
  step "Scheduling daily backups"
  cat >/etc/cron.d/katsu-backup <<EOF
# KATSU AI Autopilot — daily backup at 03:15
15 3 * * * root PROJECT_DIR=${PROJECT_DIR} ${PROJECT_DIR}/backup.sh --quiet >>/var/log/katsu-backup.log 2>&1
EOF
  chmod 644 /etc/cron.d/katsu-backup
  if command -v systemctl >/dev/null 2>&1; then systemctl enable --now cron >/dev/null 2>&1 || true; fi
  success "Daily backup scheduled (retention ${BACKUP_RETENTION_DAYS} days, dir ${BACKUP_DIR})"
fi

# ---------------------------------------------------------------------------
# 9. Summary
# ---------------------------------------------------------------------------
step "Installation complete"

API_URL="https://${API_DOMAIN}/v1"
ADMIN_URL="https://${ADMIN_DOMAIN}"

cat <<EOF

${C_BOLD}${C_GREEN}KATSU AI AUTOPILOT is running.${C_RESET}

  ${C_BOLD}API base URL${C_RESET}      ${API_URL}
  ${C_BOLD}OpenAI-compatible${C_RESET} POST ${API_URL}/chat/completions
  ${C_BOLD}Admin dashboard${C_RESET}  ${ADMIN_URL}
  ${C_BOLD}Builder & sandbox${C_RESET} ${ADMIN_URL}/builder  ${C_DIM}(AI builds projects, returns a ZIP)${C_RESET}
  ${C_BOLD}API docs${C_RESET}         ${API_URL%/v1}/docs
  ${C_BOLD}Health${C_RESET}           ${API_URL%/v1}/health

  ${C_BOLD}Admin login${C_RESET}      ${KATSU_ADMIN_EMAIL}
EOF

if [[ "${EXISTING_CONFIG}" == "1" ]]; then
  printf '  %sAdmin password%s   unchanged for the existing account (bootstrap value in .env, mode 600)\n' "$C_BOLD" "$C_RESET"
else
  printf '  %sAdmin password%s   the one you entered / auto-generated (.env, mode 600)\n' "$C_BOLD" "$C_RESET"
fi

if [[ "$KEY_CREATED" == "1" ]]; then
  cat <<EOF

  ${C_BOLD}Initial API key${C_RESET} (shown once, also stored root-only in .initial-api-key):
  ${C_YELLOW}${INITIAL_KEY}${C_RESET}
EOF
elif [[ -f "$KEY_FILE" ]]; then
  cat <<EOF

  ${C_BOLD}Initial API key${C_RESET} already exists — read it with:
  ${C_DIM}sudo cat ${KEY_FILE}${C_RESET}
EOF
fi

cat <<EOF

  ${C_DIM}Test the API:
  curl -s ${API_URL}/chat/completions \\
    -H "Authorization: Bearer \$KATSU_API_KEY" \\
    -H "Content-Type: application/json" \\
    -d '{"model":"auto","messages":[{"role":"user","content":"Hello KATSU"}]}'

  Manage the stack:
    ./status.sh          service + health overview
    ./backup.sh          create a backup now
    ./update.sh          pull reviewed release and redeploy
    ./restore.sh         restore from a backup
    ./uninstall.sh       remove containers (data preserved by default)

  Logs: docker compose logs -f backend
  Installer log: ${KATSU_LOG_FILE}${C_RESET}

${C_BOLD}Next steps:${C_RESET}
  1. Open ${ADMIN_URL} and sign in.
  2. Add external providers under Providers (optional) and test them.
  3. Point DNS at this server if you have not yet (HTTPS turns on automatically).
  4. Connect Telegram/WhatsApp under their pages, or leave them disabled.

EOF

if [[ -n "${CF_TOKEN_SAVED}" ]]; then
  warn "Cloudflare token stored in .env (mode 600). Remove it if you prefer manual DNS."
fi

exit 0
