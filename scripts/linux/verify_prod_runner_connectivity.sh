#!/usr/bin/env bash
# Run on cache-1 after runner install — P0-CI connectivity gate.
set -euo pipefail

log() { echo "[verify_prod_runner_connectivity] $*"; }

: "${PROD_APP1_SSH:?set PROD_APP1_SSH e.g. opc@10.50.2.10}"
: "${PROD_APP2_SSH:?set PROD_APP2_SSH}"
PROD_HAPROXY_HOST="${PROD_HAPROXY_HOST:-${PROD_APP1_SSH#*@}}"
SSH_OPTS="${PROD_SSH_OPTS:--o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new}"

failures=0

check() {
  local name="$1"
  shift
  if "$@"; then
    log "OK  ${name}"
  else
    log "FAIL ${name}"
    failures=$((failures + 1))
  fi
}

# shellcheck disable=SC2086
check "GitHub HTTPS" curl -fsS --connect-timeout 10 -o /dev/null https://github.com

# shellcheck disable=SC2086
check "SSH app-1" ssh ${SSH_OPTS} "$PROD_APP1_SSH" "hostname"

# shellcheck disable=SC2086
check "SSH app-2" ssh ${SSH_OPTS} "$PROD_APP2_SSH" "hostname"

if command -v nc >/dev/null 2>&1; then
  check "HAProxy :5000 (${PROD_HAPROXY_HOST})" nc -z -w 5 "$PROD_HAPROXY_HOST" 5000
else
  check "HAProxy :5000 (${PROD_HAPROXY_HOST})" timeout 5 bash -c "echo >/dev/tcp/${PROD_HAPROXY_HOST}/5000"
fi

# shellcheck disable=SC2086
check "app-1 API localhost (via SSH)" ssh ${SSH_OPTS} "$PROD_APP1_SSH" \
  "curl -fsS --connect-timeout 5 http://127.0.0.1:8000/health/live || test -f /etc/mana-guruji/api.env"

if [[ -n "${DATABASE_URL:-}" ]]; then
  REPO_ROOT="${REPO_ROOT:-/opt/mana-guruji/src/puja_platform}"
  VENV="${VENV_DIR:-/opt/mana-guruji/venv}/bin/python"
  if [[ -x "$VENV" && -f "$REPO_ROOT/scripts/deploy_preflight_live.py" ]]; then
    check "preflight-live (DATABASE_URL set)" env DATABASE_URL="$DATABASE_URL" "$VENV" "$REPO_ROOT/scripts/deploy_preflight_live.py"
  fi
else
  log "SKIP preflight-live — DATABASE_URL not set"
fi

if [[ "$failures" -gt 0 ]]; then
  log "FAILED — ${failures} check(s); fix NSG or SSH before PROD_DEPLOY_ENABLED=true"
  exit 1
fi

log "All required checks passed — safe to register GitHub secrets and smoke deploy-prod.yml"