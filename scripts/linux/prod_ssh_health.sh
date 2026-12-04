#!/usr/bin/env bash
# Curl API health on an app node via SSH (runner on cache-1 orchestrator).
set -euo pipefail

TARGET="${1:?opc@app-1-private-ip}"
PATH_SUFFIX="${2:-/health/live}"
SSH_OPTS="${PROD_SSH_OPTS:--o BatchMode=yes -o StrictHostKeyChecking=accept-new}"

if [[ "$PATH_SUFFIX" == "/health" ]]; then
  # Readiness includes sweep heartbeat (~30s tick); allow time after Celery restart.
  remote_cmd=$(cat <<'EOS'
set -euo pipefail
url="http://127.0.0.1:8000/health"
for i in $(seq 1 15); do
  code=$(curl -s -o /tmp/mg-health.json -w '%{http_code}' "$url" || true)
  if [[ "$code" == "200" ]]; then
  cat /tmp/mg-health.json
  exit 0
  fi
  sleep 5
done
echo "health readiness failed after retries (last http ${code}):" >&2
cat /tmp/mg-health.json >&2 || true
exit 1
EOS
)
  # shellcheck disable=SC2086
  ssh ${SSH_OPTS} "$TARGET" bash -s <<<"$remote_cmd"
else
  # shellcheck disable=SC2086
  ssh ${SSH_OPTS} "$TARGET" "curl -fsS --retry 5 --retry-delay 3 'http://127.0.0.1:8000${PATH_SUFFIX}'"
fi
echo "[prod_ssh_health] OK ${TARGET}${PATH_SUFFIX}"