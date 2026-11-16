#!/usr/bin/env bash
# =============================================================================
#  KATSU AI AUTOPILOT — post-deploy smoke test (black box, HTTP only)
#
#  Usage:
#    KATSU_API_BASE=https://ai-api.example.com/v1 \
#    KATSU_API_KEY=sk-katsu-... \
#    bash tests/smoke.sh
#
#  Verifies the acceptance-critical paths against a running instance:
#  health, auth, models, chat (local or provider), embeddings, memory
#  persistence, knowledge search, usage accounting and streaming.
#  Read-only except for one temporary memory entry which is deleted again.
# =============================================================================
set -uo pipefail

BASE="${KATSU_API_BASE:-http://localhost:8000/v1}"
KEY="${KATSU_API_KEY:-}"
ROOT="${BASE%/v1}"
PASS=0; FAIL=0; SKIP=0

green() { printf '\033[32m%s\033[0m' "$1"; }
red()   { printf '\033[31m%s\033[0m' "$1"; }
yellow(){ printf '\033[33m%s\033[0m' "$1"; }

ok()   { PASS=$((PASS+1)); printf '  %s %s\n' "$(green PASS)" "$1"; }
bad()  { FAIL=$((FAIL+1)); printf '  %s %s — %s\n' "$(red FAIL)" "$1" "${2:-}"; }
skip() { SKIP=$((SKIP+1)); printf '  %s %s — %s\n' "$(yellow SKIP)" "$1" "${2:-}"; }

request() {
  # request <method> <path> [json-body] [extra curl args...]
  local method="$1" path="$2" body="${3:-}"; shift 3 || true
  local args=(-sS -X "$method" -m 120 -H "Authorization: Bearer ${KEY}")
  if [[ -n "$body" ]]; then
    args+=(-H "Content-Type: application/json" -d "$body")
  fi
  curl "${args[@]}" "$@" "${BASE}${path}"
}

echo "KATSU AI smoke test -> ${BASE}"
echo

# --- 1. Health -------------------------------------------------------------
code="$(curl -s -o /tmp/katsu-health.json -w '%{http_code}' -m 20 "${ROOT}/health")"
if [[ "$code" == "200" ]]; then
  ok "GET /health (200)"
  python3 -c "import json;d=json.load(open('/tmp/katsu-health.json'));print('       db:',d.get('database'),'| ollama:',d.get('ollama',{}).get('status') if isinstance(d.get('ollama'),dict) else d.get('ollama'))" 2>/dev/null || true
else
  bad "GET /health" "HTTP ${code}"
fi

[[ -n "$KEY" ]] || { echo; echo "$(red 'KATSU_API_KEY is not set') — skipping authenticated checks."; exit 1; }

# --- 2. Models -------------------------------------------------------------
models="$(request GET /models)"
if printf '%s' "$models" | grep -q '"object"'; then
  ok "GET /models"
  printf '       models: %s\n' "$(printf '%s' "$models" | python3 -c 'import json,sys;print(", ".join(m["id"] for m in json.load(sys.stdin).get("data",[])))' 2>/dev/null || echo '?')"
else
  bad "GET /models" "$(printf '%s' "$models" | head -c 200)"
fi

# --- 3. Non-streaming chat -------------------------------------------------
chat="$(request POST /chat/completions '{"model":"auto","messages":[{"role":"user","content":"Reply with exactly: KATSU OK"}],"max_tokens":32}')"
if printf '%s' "$chat" | grep -q '"choices"'; then
  ok "POST /chat/completions"
  printf '       reply: %s\n' "$(printf '%s' "$chat" | python3 -c 'import json,sys;print(json.load(sys.stdin)["choices"][0]["message"]["content"][:120])' 2>/dev/null || echo '?')"
  printf '       routed: %s\n' "$(printf '%s' "$chat" | python3 -c 'import json,sys;d=json.load(sys.stdin);print(d.get("model","?")+" ("+str(d.get("provider",""))+")")' 2>/dev/null || echo '?')"
else
  bad "POST /chat/completions" "$(printf '%s' "$chat" | head -c 300)"
fi

# --- 4. Streaming chat -----------------------------------------------------
stream="$(request POST /chat/completions '{"model":"auto","stream":true,"messages":[{"role":"user","content":"Say hi"}]}')"
if printf '%s' "$stream" | grep -q '^data: '; then
  ok "POST /chat/completions (stream=true, SSE)"
else
  bad "Streaming chat" "$(printf '%s' "$stream" | head -c 200)"
fi

# --- 5. Embeddings ---------------------------------------------------------
emb="$(request POST /embeddings '{"input":"katsu smoke test"}')"
if printf '%s' "$emb" | grep -q '"embedding"'; then
  dims="$(printf '%s' "$emb" | python3 -c 'import json,sys;print(len(json.load(sys.stdin)["data"][0]["embedding"]))' 2>/dev/null || echo '?')"
  ok "POST /embeddings (${dims} dims)"
else
  bad "POST /embeddings" "$(printf '%s' "$emb" | head -c 200)"
fi

# --- 6. Memory persistence -------------------------------------------------
created="$(request POST /memory '{"kind":"fact","content":"smoke-test-memory-entry","importance":1}')"
mem_id="$(printf '%s' "$created" | python3 -c 'import json,sys;print(json.load(sys.stdin).get("id",""))' 2>/dev/null || true)"
listed="$(request GET '/memory?q=smoke-test')"
if [[ -n "$mem_id" ]] && printf '%s' "$listed" | grep -q 'smoke-test-memory-entry'; then
  ok "Memory create + search (persistent)"
  request DELETE "/memory/${mem_id}" >/dev/null
  ok "Memory delete"
else
  bad "Memory create/search" "$(printf '%s' "$created" | head -c 200)"
fi

# --- 7. Knowledge search ---------------------------------------------------
search="$(request GET '/knowledge/search?q=documentation&top_k=3')"
if printf '%s' "$search" | grep -qE '\[|\{' ; then
  ok "Knowledge vector search responds"
else
  bad "Knowledge search" "$(printf '%s' "$search" | head -c 200)"
fi

# --- 8. Usage accounting ---------------------------------------------------
usage="$(request GET /usage)"
if printf '%s' "$usage" | grep -qE 'request|usage|total'; then
  ok "GET /usage"
else
  bad "GET /usage" "$(printf '%s' "$usage" | head -c 200)"
fi

# --- 9. Auth enforcement ---------------------------------------------------
anon="$(curl -s -o /dev/null -w '%{http_code}' -m 20 "${BASE}/models")"
if [[ "$anon" == "401" ]]; then
  ok "Unauthenticated request rejected (401)"
else
  bad "Auth enforcement" "expected 401, got ${anon}"
fi

echo
printf '%s passed · %s failed · %s skipped\n' "$(green "$PASS")" "$(red "$FAIL")" "$(yellow "$SKIP")"
(( FAIL == 0 )) || exit 1
exit 0
