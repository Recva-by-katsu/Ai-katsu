#!/usr/bin/env bash
# KATSU AI Autopilot — optional Cloudflare DNS helper.
# Requires a zone-scoped API token with "Zone.DNS: Edit" only (least privilege).
# Sourced by install.sh. Never echoes the token.

CF_API="https://api.cloudflare.com/client/v4"

cf_public_ip() {
  local ip=""
  for url in https://api.ipify.org https://ifconfig.me/ip https://icanhazip.com; do
    ip="$(curl -4 -fsS --max-time 8 "$url" 2>/dev/null | tr -d '[:space:]')" || true
    if [[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
      printf '%s' "$ip"; return 0
    fi
  done
  return 1
}

cf_verify_token() {
  local token="$1"
  local resp
  resp="$(curl -fsS --max-time 15 -H "Authorization: Bearer ${token}" "${CF_API}/user/tokens/verify" 2>/dev/null)" || return 1
  [[ "$(printf '%s' "$resp" | jq -r '.success // false')" == "true" ]]
}

cf_zone_id() {
  local token="$1" zone_name="$2"
  curl -fsS --max-time 15 -H "Authorization: Bearer ${token}" \
    "${CF_API}/zones?name=${zone_name}" 2>/dev/null | jq -r '.result[0].id // empty'
}

# cf_upsert_a_record <token> <zone_name> <fqdn> <ip>
cf_upsert_a_record() {
  local token="$1" zone_name="$2" fqdn="$3" ip="$4" zone_id record_id resp
  zone_id="$(cf_zone_id "$token" "$zone_name")"
  [[ -n "$zone_id" ]] || { warn "Cloudflare zone ${zone_name} not found for this token."; return 1; }

  record_id="$(curl -fsS --max-time 15 -H "Authorization: Bearer ${token}" \
    "${CF_API}/zones/${zone_id}/dns_records?type=A&name=${fqdn}" 2>/dev/null | jq -r '.result[0].id // empty')"

  # DNS-only (grey cloud) by default: proxying the API domain requires the
  # operator to configure Cloudflare SSL mode explicitly, and the orange cloud
  # can break Caddy's HTTP-01 challenge and streaming responses.
  local body
  body="$(jq -nc --arg name "$fqdn" --arg content "$ip" \
    '{type:"A", name:$name, content:$content, ttl:300, proxied:false}')"

  if [[ -n "$record_id" ]]; then
    resp="$(curl -fsS --max-time 15 -X PUT -H "Authorization: Bearer ${token}" -H "Content-Type: application/json" \
      --data "$body" "${CF_API}/zones/${zone_id}/dns_records/${record_id}" 2>/dev/null)" || return 1
  else
    resp="$(curl -fsS --max-time 15 -X POST -H "Authorization: Bearer ${token}" -H "Content-Type: application/json" \
      --data "$body" "${CF_API}/zones/${zone_id}/dns_records" 2>/dev/null)" || return 1
  fi
  [[ "$(printf '%s' "$resp" | jq -r '.success // false')" == "true" ]]
}

# configure_cloudflare_dns <api_domain> <admin_domain>
configure_cloudflare_dns() {
  local api_domain="$1" admin_domain="$2"

  step "Cloudflare DNS configuration"
  if ! ask_yn "Configure DNS records automatically via Cloudflare API?" "n"; then
    cat <<EOF
${C_DIM}Create these DNS records manually at your DNS provider:
  A  ${api_domain}    -> $(cf_public_ip || echo '<YOUR_SERVER_IP>')   (DNS only / grey cloud is safest for API)
  A  ${admin_domain}  -> $(cf_public_ip || echo '<YOUR_SERVER_IP>')   (DNS only / grey cloud is safest for dashboard)
Wait for propagation, then HTTPS is issued automatically by Caddy.${C_RESET}
EOF
    return 0
  fi

  local token ip zone
  token="$(ask_secret "Cloudflare API token (Zone.DNS Edit only)")"
  [[ -n "$token" ]] || { warn "No token provided; skipping automatic DNS."; return 0; }

  if ! cf_verify_token "$token"; then
    warn "Cloudflare token verification failed. Check the token scope. Skipping automatic DNS."
    return 0
  fi
  success "Cloudflare token verified"

  ip="$(cf_public_ip)" || die "Could not determine this server's public IP address."
  info "Server public IP: ${ip}"

  zone="${CLOUDFLARE_ZONE:-}"
  if [[ -z "$zone" ]]; then
    zone="$(ask "Cloudflare zone / root domain (e.g. example.com)")"
  fi
  [[ -n "$zone" ]] || { warn "No zone given; skipping automatic DNS."; return 0; }

  local ok=0
  for fqdn in "$api_domain" "$admin_domain"; do
    if cf_upsert_a_record "$token" "$zone" "$fqdn" "$ip"; then
      success "DNS: ${fqdn} -> ${ip}"
      ok=$((ok+1))
    else
      warn "Could not set DNS for ${fqdn}. Add the A record manually."
    fi
  done

  if (( ok > 0 )); then
    dim "Waiting up to 60s for DNS propagation..."
    local tries=0
    while (( tries < 12 )); do
      if getent hosts "$api_domain" >/dev/null 2>&1; then success "DNS resolved for ${api_domain}"; break; fi
      sleep 5; tries=$((tries+1))
    done
  fi
  # Never persist the token in .env unless explicitly requested.
  if ask_yn "Store the Cloudflare token for future DNS updates in .env (root-only file)?" "n"; then
    CF_TOKEN_SAVED="$token"
  else
    CF_TOKEN_SAVED=""
  fi
}

verify_dns_records() {
  local api_domain="$1" admin_domain="$2" public_ip="$3"
  step "Verifying DNS before HTTPS activation"
  local all_ok=1 resolved
  for fqdn in "$api_domain" "$admin_domain"; do
    resolved="$(getent ahostsv4 "$fqdn" 2>/dev/null | awk 'NR==1 {print $1}')"
    if [[ -z "$resolved" ]]; then
      warn "${fqdn} does not resolve yet. HTTPS will be retried automatically by Caddy once DNS propagates."
      all_ok=0
    elif [[ -n "$public_ip" && "$resolved" != "$public_ip" ]]; then
      warn "${fqdn} resolves to ${resolved}, not ${public_ip}. If you use a proxy/CDN this can be expected."
    else
      success "${fqdn} -> ${resolved}"
    fi
  done
  return $((1 - all_ok))
}
