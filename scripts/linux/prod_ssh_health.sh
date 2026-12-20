#!/usr/bin/env bash
# Curl API health on an app node via SSH (runner on cache-1 orchestrator).
set -euo pipefail

TARGET="${1:?opc@app-1-private-ip}"
PATH_SUFFIX="${2:-/health/live}"
SSH_OPTS="${PROD_SSH_OPTS:--o BatchMode=yes -o StrictHostKeyChecking=accept-new}"

if [[ "$PATH_SUFFIX" == "/health" || "$PATH_SUFFIX" == "/health/workers" ]]; then
  # Readiness: /health = db+redis; /health/workers = Celery + sweep (token from api.env).
  remote_cmd=$(cat <<EOS
set -euo pipefail
PATH_SUFFIX="${PATH_SUFFIX}"
API_ENV=/etc/mana-guruji/api.env
url="http://127.0.0.1:8000\${PATH_SUFFIX}"
extra_args=()
if [[ "\$PATH_SUFFIX" == "/health/workers" ]]; then
  if [[ ! -f "\$API_ENV" ]]; then
    echo "missing \$API_ENV for HEALTH_WORKERS_TOKEN" >&2
    exit 1
  fi
  # api.env is root-readable on prod app nodes; opc SSH uses sudo (same as prod_ssh_celery_health).
  token=\$(sudo grep -E '^HEALTH_WORKERS_TOKEN=' "\$API_ENV" | tail -1 | cut -d= -f2- | tr -d '"' | tr -d "'")
  if [[ -z "\${token}" ]]; then
    echo "HEALTH_WORKERS_TOKEN unset in \$API_ENV" >&2
    exit 1
  fi
  extra_args=(-H "X-Health-Token: \${token}")
fi
out=/tmp/mg-health.json
for i in \$(seq 1 15); do
  code=\$(curl -s -o "\$out" -w '%{http_code}' "\${extra_args[@]}" "\$url" || true)
  if [[ "\$code" == "200" ]]; then
    cat "\$out"
    exit 0
  fi
  sleep 5
done
echo "health readiness failed after retries (last http \${code}):" >&2
cat "\$out" >&2 || true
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