#!/usr/bin/env bash
# KATSU AI Autopilot — shared installer helpers.
# Sourced by install.sh. Do not execute directly.

set -o pipefail

# ---------------------------------------------------------------------------
# Colours / logging
# ---------------------------------------------------------------------------
if [[ -t 1 ]]; then
  C_RESET=$'\033[0m'; C_BOLD=$'\033[1m'; C_DIM=$'\033[2m'
  C_RED=$'\033[31m'; C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'; C_BLUE=$'\033[34m'; C_CYAN=$'\033[36m'
else
  C_RESET=''; C_BOLD=''; C_DIM=''; C_RED=''; C_GREEN=''; C_YELLOW=''; C_BLUE=''; C_CYAN=''
fi

LOG_FILE="${KATSU_LOG_FILE:-/var/log/katsu-install.log}"

_log() {
  local level="$1"; shift
  local msg="$*"
  printf '%s [%s] %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$level" "$msg" >>"$LOG_FILE" 2>/dev/null || true
}

info()    { printf '%s\n' "${C_BLUE}•${C_RESET} $*"; _log INFO "$*"; }
success() { printf '%s\n' "${C_GREEN}✔${C_RESET} $*"; _log OK "$*"; }
warn()    { printf '%s\n' "${C_YELLOW}!${C_RESET} $*"; _log WARN "$*"; }
err()     { printf '%s\n' "${C_RED}✖${C_RESET} $*" >&2; _log ERROR "$*"; }
step()    { printf '\n%s\n' "${C_BOLD}${C_CYAN}==> $*${C_RESET}"; _log STEP "$*"; }
dim()     { printf '%s\n' "${C_DIM}$*${C_RESET}"; }

die() { err "$*"; printf '\n%s\n' "${C_RED}Installation aborted.${C_RESET}"; exit 1; }

# Secrets must never go to logs or stdout.
secret_log_note() { _log INFO "$1 (value redacted)"; }

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------
# ask "Prompt" "default" -> echoes answer (default when empty)
ask() {
  local prompt="$1" default="${2:-}" answer=""
  if [[ -n "$default" ]]; then
    read -r -p "${C_BOLD}${prompt}${C_RESET} [${C_DIM}${default}${C_RESET}]: " answer || true
    answer="${answer:-$default}"
  else
    read -r -p "${C_BOLD}${prompt}${C_RESET}: " answer || true
  fi
  printf '%s' "$answer"
}

# ask_secret "Prompt" -> echoes secret without echo
ask_secret() {
  local prompt="$1" answer=""
  read -r -s -p "${C_BOLD}${prompt}${C_RESET}: " answer || true
  printf '\n' >&2
  printf '%s' "$answer"
}

# ask_yn "Prompt" "y|n" -> exit status 0 for yes
ask_yn() {
  local prompt="$1" default="${2:-n}" answer=""
  read -r -p "${C_BOLD}${prompt}${C_RESET} [${default}]: " answer || true
  answer="${answer:-$default}"
  [[ "$answer" =~ ^[Yy]([Ee][Ss])?$ ]]
}

# ask_choice "Prompt" "1) ..." "2) ..." -> echoes index
ask_choice() {
  local prompt="$1"; shift
  local options=("$@") i answer
  printf '%s\n' "${C_BOLD}${prompt}${C_RESET}" >&2
  for i in "${!options[@]}"; do
    printf '  %s%d)%s %s\n' "$C_DIM" "$((i+1))" "$C_RESET" "${options[$i]}" >&2
  done
  while true; do
    read -r -p "Select [1]: " answer || true
    answer="${answer:-1}"
    if [[ "$answer" =~ ^[0-9]+$ ]] && (( answer >= 1 && answer <= ${#options[@]} )); then
      printf '%s' "$answer"
      return 0
    fi
    warn "Enter a number between 1 and ${#options[@]}." >&2
  done
}

# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------
gen_secret() { openssl rand -hex "${1:-32}"; }
gen_password() { openssl rand -base64 24 | tr -d '/+=' | cut -c1-24; }

valid_domain() {
  [[ "$1" =~ ^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}$ ]]
}

valid_email() { [[ "$1" =~ ^[^@[:space:]]+@[^@[:space:]]+\.[a-zA-Z]{2,}$ ]]; }

# Escape a value for dotenv (no newlines/quotes).
env_escape() { printf '%s' "$1" | sed -e 's/[\\"]/\\&/g' -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//'; }

# Upsert KEY=VALUE in a file.
env_set() {
  local file="$1" key="$2" value="$3" tmp
  tmp="$(mktemp)"
  awk -v k="$key" -v v="$value" '
    BEGIN { found = 0 }
    $0 ~ "^" k "=" { print k "=" v; found = 1; next }
    { print }
    END { if (!found) print k "=" v }
  ' "$file" >"$tmp" && cat "$tmp" >"$file"
  rm -f "$tmp"
}

# Read KEY from .env (last occurrence), empty when missing.
env_get() {
  local file="$1" key="$2"
  [[ -f "$file" ]] || return 0
  # grep exits 1 when the key is absent; never let that abort a set -e script.
  grep -E "^${key}=" "$file" 2>/dev/null | tail -n1 | cut -d= -f2- || true
}

# ---------------------------------------------------------------------------
# System detection
# ---------------------------------------------------------------------------
detect_os() {
  OS_ID="unknown"; OS_VERSION="unknown"; OS_PRETTY="unknown"
  if [[ -r /etc/os-release ]]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    OS_ID="${ID:-unknown}"
    OS_VERSION="${VERSION_ID:-unknown}"
    OS_PRETTY="${PRETTY_NAME:-unknown}"
  fi
}

detect_resources() {
  CPU_CORES="$(nproc 2>/dev/null || echo 1)"
  MEM_MB="$(awk '/MemTotal/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null || echo 0)"
  DISK_FREE_MB="$(df -Pm / 2>/dev/null | awk 'NR==2 {print $4}')"
  ARCH="$(uname -m)"
}

check_requirements() {
  step "System compatibility check"
  info "OS: ${OS_PRETTY}"
  info "CPU: ${CPU_CORES} vCPU | RAM: $((MEM_MB/1024)) GB | Disk free: $((DISK_FREE_MB/1024)) GB | Arch: ${ARCH}"

  [[ "$ARCH" == "x86_64" || "$ARCH" == "aarch64" ]] || die "Unsupported architecture: ${ARCH} (x86_64 or aarch64 required)."
  if [[ "$OS_ID" != "ubuntu" ]]; then
    warn "This installer is tuned for Ubuntu 22.04. Detected: ${OS_PRETTY}. Continuing, but some steps may need manual fixes."
  fi
  if [[ "${OS_VERSION}" != "22.04" && "$OS_ID" == "ubuntu" ]]; then
    warn "Ubuntu ${OS_VERSION} detected. 22.04 is recommended."
  fi

  (( CPU_CORES >= 2 )) || warn "Only ${CPU_CORES} vCPU detected. 4 vCPU recommended; local inference will be slow."
  (( MEM_MB >= 3500 )) || warn "Only $((MEM_MB/1024)) GB RAM detected. 8 GB recommended."
  (( DISK_FREE_MB >= 12000 )) || warn "Only $((DISK_FREE_MB/1024)) GB free disk. 20 GB+ recommended."

  info "Checking network connectivity..."
  if ! curl -fsS --max-time 10 https://api.github.com/zen >/dev/null 2>&1; then
    warn "Could not reach api.github.com. Continuing; image/model downloads may fail."
  else
    success "Internet connectivity OK"
  fi

  # SSH port detection so the firewall never locks the operator out.
  SSH_PORT="${SSH_PORT:-22}"
  if [[ -n "${SSH_CONNECTION:-}" ]]; then
    local detected_ssh
    detected_ssh="$(printf '%s' "$SSH_CONNECTION" | awk '{print $4}')"
    if [[ -n "$detected_ssh" ]]; then SSH_PORT="$detected_ssh"; fi
  fi
  info "SSH port in use: ${SSH_PORT}"

  for port in 80 443; do
    if ss -ltn "( sport = :${port} )" 2>/dev/null | grep -q LISTEN; then
      warn "Port ${port} is already in use. Stop the conflicting service or HTTPS will fail."
    fi
  done
}

ensure_packages() {
  local pkgs=(curl ca-certificates gnupg jq openssl ufw rsync)
  local missing=()
  for p in "${pkgs[@]}"; do
    dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p")
  done
  ((${#missing[@]})) || { success "Base packages present"; return 0; }
  info "Installing base packages: ${missing[*]}"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq && apt-get install -y -qq "${missing[@]}" >/dev/null || die "Failed to install base packages."
  success "Base packages installed"
}

install_docker() {
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    success "Docker $(docker --version | awk '{print $3}' | tr -d ,) and Compose plugin already installed"
    return 0
  fi
  step "Installing Docker Engine + Compose plugin"
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc || die "Could not download Docker GPG key."
  chmod a+r /etc/apt/keyrings/docker.asc
  printf 'deb [arch=%s signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu %s stable\n' \
    "$(dpkg --print-architecture)" "$(. /etc/os-release && echo "${VERSION_CODENAME:-jammy}")" >/etc/apt/sources.list.d/docker.list
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null \
    || die "Docker installation failed."
  systemctl enable --now docker >/dev/null 2>&1 || true
  docker compose version >/dev/null 2>&1 || die "Docker Compose plugin missing after install."
  success "Docker installed"
}

configure_firewall() {
  step "Configuring firewall"
  if ! command -v ufw >/dev/null 2>&1; then
    warn "ufw not available; configure your cloud firewall to allow only ${SSH_PORT}/tcp, 80/tcp, 443/tcp."
    return 0
  fi
  ufw allow "${SSH_PORT}/tcp" >/dev/null 2>&1 || true
  ufw allow 80/tcp >/dev/null 2>&1 || true
  ufw allow 443/tcp >/dev/null 2>&1 || true
  if ! ufw status | grep -q "Status: active"; then
    if ask_yn "Enable ufw firewall now (allows ${SSH_PORT}, 80, 443)?" "y"; then
      ufw --force enable >/dev/null 2>&1 || warn "Could not enable ufw automatically."
    fi
  fi
  success "Firewall rules: ${SSH_PORT}/tcp, 80/tcp, 443/tcp only (all internal services stay on the Docker network)"
}
