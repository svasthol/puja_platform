#!/usr/bin/env bash
# Curl API health on an app node via SSH (runner on cache-1 orchestrator).
set -euo pipefail

TARGET="${1:?opc@app-1-private-ip}"
PATH_SUFFIX="${2:-/health/live}"
SSH_OPTS="${PROD_SSH_OPTS:--o BatchMode=yes -o StrictHostKeyChecking=accept-new}"
VENV_PY="${PROD_VENV_PY:-/opt/mana-guruji/venv/bin/python}"
REPO_ROOT="${PROD_REPO_DIR:-/opt/mana-guruji/src/puja_platform}"

if [[ "$PATH_SUFFIX" == "/health" || "$PATH_SUFFIX" == "/health/workers" ]]; then
  # Quoted heredoc — only PATH_SUFFIX/VENV_PY/REPO_ROOT injected from orchestrator.
  # Token read on app node via dotenv (avoids grep CRLF → uvicorn "Invalid HTTP request").
  # shellcheck disable=SC2086
  ssh ${SSH_OPTS} "$TARGET" bash -s "$PATH_SUFFIX" "$VENV_PY" "$REPO_ROOT" <<'REMOTE'
set -euo pipefail
PATH_SUFFIX="$1"
VENV_PY="$2"
REPO_ROOT="$3"
API_ENV=/etc/mana-guruji/api.env
url="http://127.0.0.1:8000${PATH_SUFFIX}"
out=/tmp/mg-health.json
read_script="${REPO_ROOT}/scripts/linux/read_health_workers_token.py"

health_curl() {
  local -a curl_args=(
    -sS --http1.1 -o "$out" -w '%{http_code}'
  )
  if [[ "$PATH_SUFFIX" == "/health/workers" ]]; then
    if [[ ! -f "$API_ENV" ]]; then
      echo "missing ${API_ENV} for HEALTH_WORKERS_TOKEN" >&2
      return 2
    fi
    if [[ ! -x "$VENV_PY" ]] || [[ ! -f "$read_script" ]]; then
      echo "missing venv (${VENV_PY}) or read_health_workers_token.py" >&2
      return 2
    fi
    token="$(sudo "$VENV_PY" "$read_script" "$API_ENV")" || return 2
    curl_args+=(-H "X-Health-Token: ${token}")
  fi
  curl "${curl_args[@]}" "$url"
}

max_tries=15
if [[ "$PATH_SUFFIX" == "/health/workers" ]]; then
  max_tries=24
fi
for i in $(seq 1 "$max_tries"); do
  code="$(health_curl 2>/tmp/mg-health.err || true)"
  if [[ "$code" == "200" ]]; then
    cat "$out"
    exit 0
  fi
  sleep 5
done
echo "health readiness failed after retries (last http ${code}):" >&2
cat /tmp/mg-health.err >&2 2>/dev/null || true
cat "$out" >&2 || true
exit 1
REMOTE
else
  # shellcheck disable=SC2086
  ssh ${SSH_OPTS} "$TARGET" "curl -fsS --retry 5 --retry-delay 3 'http://127.0.0.1:8000${PATH_SUFFIX}'"
fi
echo "[prod_ssh_health] OK ${TARGET}${PATH_SUFFIX}"