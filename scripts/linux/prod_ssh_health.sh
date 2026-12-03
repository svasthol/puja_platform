#!/usr/bin/env bash
# Curl API health on an app node via SSH (runner on cache-1 orchestrator).
set -euo pipefail

TARGET="${1:?opc@app-1-private-ip}"
PATH_SUFFIX="${2:-/health/live}"
SSH_OPTS="${PROD_SSH_OPTS:--o BatchMode=yes -o StrictHostKeyChecking=accept-new}"

# shellcheck disable=SC2086
ssh ${SSH_OPTS} "$TARGET" "curl -fsS --retry 5 --retry-delay 3 'http://127.0.0.1:8000${PATH_SUFFIX}'"
echo "[prod_ssh_health] OK ${TARGET}"