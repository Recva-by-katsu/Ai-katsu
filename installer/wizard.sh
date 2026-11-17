#!/usr/bin/env bash
# KATSU AI Autopilot — interactive configuration wizard.
# Sourced by install.sh. Every section is skippable and safe to re-run.

wizard_intro() {
  step "Configuration wizard"
  if [[ "${EXISTING_CONFIG}" == "1" ]]; then
    dim "Existing .env detected — current values are offered as defaults."
    dim "Nothing is deleted when re-running the installer: database, memory, documents and credentials are preserved."
  fi
  dim "Press Enter to accept the default in [brackets]. All integrations can be skipped now and configured later in the dashboard."
}

# --- A. Domains ------------------------------------------------------------
wizard_domain() {
  step "A. Domain configuration"

  if [[ "${NON_INTERACTIVE}" == "1" ]]; then
    API_DOMAIN="${API_DOMAIN:-ai-api.example.com}"
    ADMIN_DOMAIN="${ADMIN_DOMAIN:-ai-admin.example.com}"
    CONTACT_EMAIL="${CONTACT_EMAIL:-admin@example.com}"
    return 0
  fi

  while true; do
    API_DOMAIN="$(ask "API domain (e.g. ai-api.example.com)" "${API_DOMAIN:-ai-api.example.com}")"
    if valid_domain "$API_DOMAIN"; then break; fi
    warn "Invalid domain format. Example: ai-api.example.com"
  done

  while true; do
    ADMIN_DOMAIN="$(ask "Admin dashboard domain (e.g. ai-admin.example.com)" "${ADMIN_DOMAIN:-ai-admin.example.com}")"
    if valid_domain "$ADMIN_DOMAIN"; then break; fi
    warn "Invalid domain format. Example: ai-admin.example.com"
  done

  # Caddy cannot serve two different site blocks on the same address: identical
  # domains make the container exit and the whole stack unreachable.
  while true; do
    if [[ "$ADMIN_DOMAIN" == "$API_DOMAIN" ]]; then
      warn "The API and the dashboard need separate domains — Caddy cannot serve both on one address."
      ADMIN_DOMAIN="$(ask "Admin dashboard domain (e.g. dash-${API_DOMAIN})" "dash-${API_DOMAIN}")"
      continue
    fi
    if ! valid_domain "$ADMIN_DOMAIN"; then
      warn "Invalid domain format. Example: dash-${API_DOMAIN}"
      ADMIN_DOMAIN="$(ask "Admin dashboard domain" "dash-${API_DOMAIN}")"
      continue
    fi
    break
  done

  while true; do
    CONTACT_EMAIL="$(ask "Contact email for Let's Encrypt SSL" "${CONTACT_EMAIL:-admin@${API_DOMAIN#*.}}")"
    if valid_email "$CONTACT_EMAIL"; then break; fi
    warn "Invalid email address."
  done

  DNS_PROVIDER="$(ask "DNS provider (manual/cloudflare)" "${DNS_PROVIDER:-manual}")"
  DNS_PROVIDER="$(printf '%s' "$DNS_PROVIDER" | tr '[:upper:]' '[:lower:]')"
  [[ "$DNS_PROVIDER" == "cloudflare" ]] || DNS_PROVIDER="manual"

  if [[ "$DNS_PROVIDER" == "cloudflare" && "${NON_INTERACTIVE}" != "1" ]]; then
    configure_cloudflare_dns "$API_DOMAIN" "$ADMIN_DOMAIN"
  fi
}

# --- B. Administrator ------------------------------------------------------
wizard_admin() {
  step "B. Administrator account"

  if [[ "${EXISTING_CONFIG}" == "1" ]]; then
    dim "Admin credentials already exist in .env and are never overwritten automatically."
    if [[ "${NON_INTERACTIVE}" == "1" ]] || ! ask_yn "Change the configured admin email/password?" "n"; then
      KATSU_ADMIN_EMAIL="${KATSU_ADMIN_EMAIL:-admin@${API_DOMAIN#*.}}"
      KATSU_ADMIN_PASSWORD="${KATSU_ADMIN_PASSWORD:-$(gen_password)}"
      dim "Existing admin is preserved (the seeder never resets an existing account)."
      return 0
    fi
  fi

  if [[ "${NON_INTERACTIVE}" == "1" ]]; then
    KATSU_ADMIN_EMAIL="${KATSU_ADMIN_EMAIL:-admin@${API_DOMAIN#*.}}"
    KATSU_ADMIN_PASSWORD="${KATSU_ADMIN_PASSWORD:-$(gen_password)}"
    return 0
  fi

  while true; do
    KATSU_ADMIN_EMAIL="$(ask "Admin email" "${KATSU_ADMIN_EMAIL:-admin@${API_DOMAIN#*.}}")"
    if valid_email "$KATSU_ADMIN_EMAIL"; then break; fi
    warn "Invalid email. Use a real domain (reserved TLDs such as .local are rejected)."
  done

  local pw confirm
  while true; do
    pw="$(ask_secret "Admin password (press Enter to generate a strong one)")"
    if [[ -z "$pw" ]]; then
      pw="$(gen_password)"
      dim "Generated a strong password automatically."
      break
    fi
    if (( ${#pw} < 10 )); then
      warn "Password must be at least 10 characters."
      continue
    fi
    if [[ "$pw" =~ [[:space:]\"\'\\] ]]; then
      warn "Password must not contain spaces, quotes or backslashes (it is stored in .env)."
      continue
    fi
    confirm="$(ask_secret "Repeat admin password")"
    if [[ "$pw" == "$confirm" ]]; then break; fi
    warn "Passwords do not match."
  done
  KATSU_ADMIN_PASSWORD="$pw"
  secret_log_note "Admin password set for ${KATSU_ADMIN_EMAIL}"
}

# --- C. AI -----------------------------------------------------------------
wizard_ai() {
  step "C. AI configuration"

  if [[ "${NON_INTERACTIVE}" == "1" ]]; then
    ENABLE_LOCAL="${ENABLE_LOCAL:-true}"
    ENABLE_EXTERNAL="${ENABLE_EXTERNAL:-false}"
    OLLAMA_DEFAULT_MODEL="${OLLAMA_DEFAULT_MODEL:-qwen2.5:1.5b}"
    ROUTER_DEFAULT="${ROUTER_DEFAULT:-hybrid}"
    ROUTER_FALLBACK="${ROUTER_FALLBACK:-true}"
    return 0
  fi

  if ask_yn "Enable local AI via Ollama (CPU inference, recommended)?" "$( [[ "${ENABLE_LOCAL}" == "false" ]] && echo n || echo y )"; then
    ENABLE_LOCAL="true"
    local choice
    choice="$(ask_choice "Select the initial local model (only one is downloaded):" \
      "Qwen2.5 1.5B Q4 — best speed/quality balance for 8 GB RAM (recommended)" \
      "Qwen2.5 3B Q4 — higher quality, slower on CPU" \
      "Llama 3.2 1B Q4 — fastest, lowest RAM")"
    case "$choice" in
      1) OLLAMA_DEFAULT_MODEL="qwen2.5:1.5b" ;;
      2) OLLAMA_DEFAULT_MODEL="qwen2.5:3b" ;;
      3) OLLAMA_DEFAULT_MODEL="llama3.2:1b" ;;
      *) OLLAMA_DEFAULT_MODEL="qwen2.5:1.5b" ;;
    esac
    dim "Selected model: ${OLLAMA_DEFAULT_MODEL} (pull it now? You will be asked at the end.)"
  else
    ENABLE_LOCAL="false"
    OLLAMA_DEFAULT_MODEL="qwen2.5:1.5b"
    warn "Local AI disabled. External providers must be configured in the dashboard."
  fi

  if ask_yn "Enable external AI providers (OpenAI-compatible APIs)?" "$( [[ "${ENABLE_EXTERNAL}" == "true" ]] && echo y || echo n )"; then
    ENABLE_EXTERNAL="true"
    dim "Provider credentials are added in Dashboard → Providers (never stored in this wizard)."
    dim "You can add OpenAI, OpenRouter, Groq, Mistral, Together, DeepSeek, local vLLM, or any OpenAI-compatible endpoint."
  else
    ENABLE_EXTERNAL="false"
  fi

  local router_choice
  router_choice="$(ask_choice "Default routing policy:" \
    "Hybrid — local for simple chat, external for complex reasoning (recommended)" \
    "Local only — maximum privacy, no external calls" \
    "External only — maximum capability")"
  case "$router_choice" in
    1) ROUTER_DEFAULT="hybrid" ;;
    2) ROUTER_DEFAULT="local" ;;
    3) ROUTER_DEFAULT="external" ;;
  esac

  if ask_yn "Enable automatic fallback when a provider is unavailable?" "y"; then
    ROUTER_FALLBACK="true"
  else
    ROUTER_FALLBACK="false"
  fi
}

# --- D. Learning -----------------------------------------------------------
wizard_learning() {
  step "D. Web research & learning"

  if [[ "${NON_INTERACTIVE}" == "1" ]]; then
    RESEARCH_ENABLED="${RESEARCH_ENABLED:-false}"
    RESEARCH_INTERVAL_HOURS="${RESEARCH_INTERVAL_HOURS:-6}"
    RESEARCH_REQUIRE_APPROVAL="${RESEARCH_REQUIRE_APPROVAL:-true}"
    return 0
  fi

  if ask_yn "Enable autonomous web research (updates RAG knowledge only, never model weights)?" "$( [[ "${RESEARCH_ENABLED}" == "true" ]] && echo y || echo n )"; then
    RESEARCH_ENABLED="true"
    local interval
    interval="$(ask_choice "Learning interval:" "Every 1 hour" "Every 3 hours" "Every 6 hours (recommended)" "Every 12 hours" "Every 24 hours")"
    case "$interval" in
      1) RESEARCH_INTERVAL_HOURS="1" ;;
      2) RESEARCH_INTERVAL_HOURS="3" ;;
      3) RESEARCH_INTERVAL_HOURS="6" ;;
      4) RESEARCH_INTERVAL_HOURS="12" ;;
      5) RESEARCH_INTERVAL_HOURS="24" ;;
    esac
    if ask_yn "Require admin approval before new knowledge becomes searchable?" "y"; then
      RESEARCH_REQUIRE_APPROVAL="true"
    else
      RESEARCH_REQUIRE_APPROVAL="false"
      warn "Auto-approval enabled: fetched web content will be searchable immediately after indexing."
    fi
    dim "Trusted sources are managed in Dashboard → Web Learning (official docs, changelogs, security advisories, RSS)."
  else
    RESEARCH_ENABLED="false"
    RESEARCH_INTERVAL_HOURS="6"
    RESEARCH_REQUIRE_APPROVAL="true"
  fi
}

# --- E. Integrations -------------------------------------------------------
wizard_integrations() {
  step "E. Integrations (optional — press Enter to skip any)"

  if [[ "${NON_INTERACTIVE}" == "1" ]]; then
    TELEGRAM_BOT_TOKEN="${TELEGRAM_BOT_TOKEN:-}"
    TELEGRAM_WEBHOOK_SECRET="${TELEGRAM_WEBHOOK_SECRET:-}"
    WHATSAPP_ACCESS_TOKEN="${WHATSAPP_ACCESS_TOKEN:-}"
    WHATSAPP_PHONE_NUMBER_ID="${WHATSAPP_PHONE_NUMBER_ID:-}"
    WHATSAPP_VERIFY_TOKEN="${WHATSAPP_VERIFY_TOKEN:-}"
    return 0
  fi

  if ask_yn "Configure Telegram bot?" "$( [[ -n "${TELEGRAM_BOT_TOKEN}" ]] && echo y || echo n )"; then
    TELEGRAM_BOT_TOKEN="$(ask_secret "Telegram bot token (from @BotFather, blank to skip)")"
    if [[ -n "$TELEGRAM_BOT_TOKEN" ]]; then
      TELEGRAM_WEBHOOK_SECRET="${TELEGRAM_WEBHOOK_SECRET:-$(gen_secret 24)}"
      secret_log_note "Telegram bot token configured"
      dim "Webhook URL: https://${API_DOMAIN}/v1/telegram/webhook (set after install)"
    fi
  fi

  if ask_yn "Configure WhatsApp Cloud API?" "$( [[ -n "${WHATSAPP_ACCESS_TOKEN}" ]] && echo y || echo n )"; then
    WHATSAPP_ACCESS_TOKEN="$(ask_secret "WhatsApp Cloud API access token (blank to skip)")"
    if [[ -n "$WHATSAPP_ACCESS_TOKEN" ]]; then
      WHATSAPP_PHONE_NUMBER_ID="$(ask "WhatsApp phone number ID" "${WHATSAPP_PHONE_NUMBER_ID:-}")"
      WHATSAPP_VERIFY_TOKEN="${WHATSAPP_VERIFY_TOKEN:-$(gen_secret 24)}"
      secret_log_note "WhatsApp credentials configured"
      dim "Webhook URL: https://${API_DOMAIN}/v1/whatsapp/webhook"
    fi
  fi
}

# --- F. Backup -------------------------------------------------------------
wizard_backup() {
  step "F. Backup configuration"

  if [[ "${NON_INTERACTIVE}" == "1" ]]; then
    BACKUP_DIR="${BACKUP_DIR:-${PROJECT_DIR}/backups}"
    BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-7}"
    BACKUP_ENABLE_CRON="${BACKUP_ENABLE_CRON:-false}"
    return 0
  fi

  BACKUP_DIR="$(ask "Local backup directory" "${BACKUP_DIR:-${PROJECT_DIR}/backups}")"
  BACKUP_RETENTION_DAYS="$(ask "Backup retention (days)" "${BACKUP_RETENTION_DAYS:-7}")"
  [[ "$BACKUP_RETENTION_DAYS" =~ ^[0-9]+$ ]] || BACKUP_RETENTION_DAYS=7

  if ask_yn "Schedule automatic daily backups (cron 03:15)?" "y"; then
    BACKUP_ENABLE_CRON="true"
    local remote
    remote="$(ask "Optional remote backup target (rsync path, blank to skip)" "${BACKUP_REMOTE:-}")"
    BACKUP_REMOTE="$remote"
  else
    BACKUP_ENABLE_CRON="false"
  fi
  dim "Backups include the PostgreSQL dump, uploaded knowledge files, research metadata, memory data and configuration."
  dim "Runtime data is never committed to GitHub."
}
