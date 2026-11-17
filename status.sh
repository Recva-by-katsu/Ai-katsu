#!/usr/bin/env bash
# =============================================================================
#  KATSU AI AUTOPILOT — status overview
#  Usage: bash status.sh [--json]
#  Read-only: safe to run any time, non-root friendly (docker group required).
# =============================================================================
set -uo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

JSON=0
[[ "${1:-}" == "--json" ]] && JSON=1
if [[ -t 1 && "$JSON" == "0" ]]; then
  B=$'\033[1m'; R=$'\033[0m'; G=$'\033[32m'; Y=$'\033[33m'; C=$'\033[36m'; D=$'\033[2m'
else
  B=''; R=''; G=''; Y=''; C=''; D=''
fi

env_get() { grep -E "^${1}=" .env 2>/dev/null | tail -n1 | cut -d= -f2- || true; }
have_docker() { command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; }

API_DOMAIN="$(env_get API_DOMAIN)"; API_DOMAIN="${API_DOMAIN:-ai-api.example.com}"
ADMIN_DOMAIN="$(env_get ADMIN_DOMAIN)"; ADMIN_DOMAIN="${ADMIN_DOMAIN:-ai-admin.example.com}"
MODEL="$(env_get OLLAMA_DEFAULT_MODEL)"; MODEL="${MODEL:-qwen2.5:1.5b}"

if ! have_docker; then
  printf '%s✖ Docker is not available or the current user cannot access it.%s\n' "$Y" "$R"
  printf '%s  Try: sudo bash status.sh%s\n' "$D" "$R"
  exit 1
fi

compose_services() { docker compose ps --format '{{.Service}}|{{.State}}|{{.Status}}' 2>/dev/null; }

health_ok() {
  docker compose exec -T backend curl -fsS --max-time 4 http://localhost:8000/healthz >/dev/null 2>&1
}

backup_latest() {
  local dir; dir="$(env_get BACKUP_DIR)"; dir="${dir:-${PROJECT_DIR}/backups}"
  [[ "$dir" == /* ]] || dir="${PROJECT_DIR}/${dir#./}"
  find "$dir" -maxdepth 1 -name 'katsu-backup-*.tar.gz' -type f -printf '%T@ %p\n' 2>/dev/null \
    | sort -rn | head -n1 | cut -d' ' -f2-
}

if [[ "$JSON" == "1" ]]; then
  HEALTHY=false; health_ok && HEALTHY=true
  printf '{"healthy":%s,"api_domain":"%s","admin_domain":"%s","model":"%s","services":[' \
    "$HEALTHY" "$API_DOMAIN" "$ADMIN_DOMAIN" "$MODEL"
  first=1
  while IFS='|' read -r svc state status; do
    [[ -n "$svc" ]] || continue
    (( first )) || printf ','
    first=0
    printf '{"service":"%s","state":"%s","status":"%s"}' "$svc" "$state" "$status"
  done < <(compose_services)
  printf '],"disk_free_mb":%s,"mem_available_mb":%s,"last_backup":"%s"}\n' \
    "$(df -Pm / | awk 'NR==2 {print $4}')" \
    "$(awk '/MemAvailable/ {printf "%d", $2/1024}' /proc/meminfo)" \
    "$(basename "$(backup_latest 2>/dev/null)" 2>/dev/null || true)"
  exit 0
fi

printf '\n%sKATSU AI AUTOPILOT — status%s\n' "$B$C" "$R"
printf '%s%s%s\n\n' "$D" "────────────────────────────────────────────────────────────" "$R"

printf '%sServices%s\n' "$B" "$R"
while IFS='|' read -r svc state status; do
  [[ -n "$svc" ]] || continue
  colour="$G"; [[ "$state" == "running" ]] || colour="$Y"
  printf '  %s%-8s%s %-18s %s%s%s\n' "$colour" "●" "$R" "$svc" "$D" "$status" "$R"
done < <(compose_services)

printf '\n%sHealth%s\n' "$B" "$R"
if health_ok; then
  printf '  %s✔%s API /healthz responding\n' "$G" "$R"
else
  printf '  %s✖%s API /healthz not responding — docker compose logs backend\n' "$Y" "$R"
fi

printf '\n%sBuilder sandbox%s\n' "$B" "$R"
if docker compose exec -T sandbox curl -fsS --max-time 4 http://localhost:8100/health >/dev/null 2>&1; then
  printf '  %s✔%s runner healthy — AI can build projects / render video\n' "$G" "$R"
else
  printf '  %s✖%s sandbox not responding — docker compose logs sandbox\n' "$Y" "$R"
fi

printf '\n%sEndpoints%s\n' "$B" "$R"
printf '  API        https://%s/v1\n' "$API_DOMAIN"
printf '  Dashboard  https://%s\n' "$ADMIN_DOMAIN"
printf '  API docs   https://%s/docs\n' "$API_DOMAIN"

printf '\n%sLocal model%s\n' "$B" "$R"
MODELS="$(docker compose exec -T ollama ollama list 2>/dev/null | awk 'NR>1 {print "  " $0}')"
if [[ -n "$MODELS" ]]; then
  printf '%s\n' "$MODELS"
  printf '  %sConfigured default: %s%s\n' "$D" "$MODEL" "$R"
else
  printf '  %sNo models installed (or Ollama stopped). Pull one from Dashboard → Models.%s\n' "$D" "$R"
fi

printf '\n%sResources%s\n' "$B" "$R"
printf '  Disk free      %s\n' "$(df -Ph / | awk 'NR==2 {print $4}')"
printf '  Memory free    %s\n' "$(awk '/MemAvailable/ {printf "%.1f GB", $2/1024/1024}' /proc/meminfo)"
printf '  Load average   %s\n' "$(cut -d' ' -f1-3 /proc/loadavg)"
printf '  %sContainer usage:%s\n' "$D" "$R"
docker stats --no-stream --format '  {{.Name}}: CPU {{.CPUPerc}} | RAM {{.MemUsage}}' 2>/dev/null | head -n 8

LAST_BACKUP="$(backup_latest 2>/dev/null)"
printf '\n%sBackups%s\n' "$B" "$R"
if [[ -n "$LAST_BACKUP" ]]; then
  printf '  Latest: %s (%s)\n' "$(basename "$LAST_BACKUP")" "$(du -h "$LAST_BACKUP" | cut -f1)"
else
  printf '  %sNo backups yet — run: sudo bash backup.sh%s\n' "$Y" "$R"
fi

printf '\n%sAlerts%s\n' "$B" "$R"
DISK_FREE_MB="$(df -Pm / | awk 'NR==2 {print $4}')"
if (( DISK_FREE_MB < 3000 )); then
  printf '  %s! Low disk space (%s MB free)%s\n' "$Y" "$DISK_FREE_MB" "$R"
else
  printf '  %s✔ Disk space OK%s\n' "$G" "$R"
fi
if docker compose ps --status exited --format '{{.Service}}' 2>/dev/null | grep -q .; then
  printf '  %s! One or more services exited%s\n' "$Y" "$R"
else
  printf '  %s✔ No exited services%s\n' "$G" "$R"
fi
printf '\n'
