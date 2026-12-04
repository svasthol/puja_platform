#!/usr/bin/env bash
# Phase F0 gate — run on cache-1 (orchestrator) after: source Vault or export PROD_APP*_SSH.
# Usage:
#   source scripts/linux/load_prod_orchestrator_from_vault.sh   # optional
#   export PROD_APP1_SSH=opc@10.50.1.167 PROD_APP2_SSH=opc@10.50.1.207
#   export REDISCLI_AUTH='…'   # optional — Redis PING from app-1
#   bash scripts/linux/verify_prod_phase_f0.sh
set -euo pipefail

log() { echo "[verify_prod_phase_f0] $*"; }

PROD_APP1_SSH="${PROD_APP1_SSH:-opc@10.50.1.167}"
PROD_APP2_SSH="${PROD_APP2_SSH:-opc@10.50.1.207}"
CACHE_REDIS_HOST="${CACHE_REDIS_HOST:-10.50.2.144}"
SSH_OPTS="${PROD_SSH_OPTS:--o BatchMode=yes -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new}"

failures=0
pass() { log "OK   $1"; }
fail() { log "FAIL $1"; failures=$((failures + 1)); }

ssh_app() {
  # shellcheck disable=SC2086
  ssh ${SSH_OPTS} "$1" "$2"
}

check_listen() {
  local host_ssh="$1" label="$2" port="$3"
  if ssh_app "$host_ssh" "ss -lntp 2>/dev/null | grep -q ':${port} '"; then
    pass "${label} :${port} listening (${host_ssh})"
    ssh_app "$host_ssh" "ss -lntp 2>/dev/null | grep ':${port} ' || true"
  else
    fail "${label} :${port} not listening (${host_ssh})"
  fi
}

log "F0 — Phase F prerequisites (cache-1 → apps)"

# shellcheck disable=SC2086
if ssh_app "$PROD_APP1_SSH" "hostname"; then
  pass "SSH app-1 ${PROD_APP1_SSH}"
else
  fail "SSH app-1 ${PROD_APP1_SSH}"
fi

# shellcheck disable=SC2086
if ssh_app "$PROD_APP2_SSH" "hostname"; then
  pass "SSH app-2 ${PROD_APP2_SSH}"
else
  fail "SSH app-2 ${PROD_APP2_SSH}"
fi

check_listen "$PROD_APP1_SSH" "app-1 HAProxy" 5000
check_listen "$PROD_APP1_SSH" "app-1 PgBouncer" 6432
check_listen "$PROD_APP2_SSH" "app-2 HAProxy" 5000
check_listen "$PROD_APP2_SSH" "app-2 PgBouncer" 6432

if command -v nc >/dev/null 2>&1; then
  if nc -z -w 5 "${PROD_APP1_SSH#*@}" 5000; then
    pass "cache-1 → app-1 :5000 (HAProxy)"
  else
    fail "cache-1 → app-1 :5000 (NSG / HAProxy)"
  fi
else
  log "SKIP nc — install nmap-ncat on cache-1 for :5000 probe"
fi

if [[ -n "${REDISCLI_AUTH:-}" ]]; then
  if ssh_app "$PROD_APP1_SSH" "command -v redis-cli >/dev/null && redis-cli -h '${CACHE_REDIS_HOST}' ping" | grep -q PONG; then
    pass "Redis PONG from app-1 → ${CACHE_REDIS_HOST}"
  else
    fail "Redis PONG from app-1 (install redis-cli on app or fix NSG/password)"
  fi
else
  log "SKIP Redis PING — set REDISCLI_AUTH on cache-1 to test"
fi

if [[ -d /opt/mana-guruji/src/puja_platform/.git ]]; then
  pass "cache-1 repo clone present"
else
  log "WARN cache-1 repo missing (CI runner still OK if REPO_ROOT set elsewhere)"
fi

for app in "$PROD_APP1_SSH" "$PROD_APP2_SSH"; do
  if ssh_app "$app" "test -f /etc/mana-guruji/api.env"; then
    pass "${app} has /etc/mana-guruji/api.env (Phase F3+)"
  else
    log "INFO ${app} — no api.env yet (expected before F3)"
  fi
  if ssh_app "$app" "test -x /opt/mana-guruji/venv/bin/python"; then
    pass "${app} venv /opt/mana-guruji/venv"
  else
    log "INFO ${app} — venv missing (F2)"
  fi
done

if [[ "$failures" -gt 0 ]]; then
  log "F0 FAILED — ${failures} blocking check(s). Fix D7/data tier before api.env."
  exit 1
fi

log "F0 PASSED — safe to proceed F1–F3 (PgBouncer already up on both apps)."
exit 0