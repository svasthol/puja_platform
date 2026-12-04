#!/usr/bin/env bash
# Run remote_production_deploy.sh on app fleet nodes (rolling).
#
# Modes:
#   - Legacy (runner on app-1): PROD_PEER_SSH=app-2, run_local + run_remote.
#   - Orchestrator (runner on cache-1, recommended): PROD_FLEET_ORCHESTRATOR=1,
#     PROD_APP1_SSH + PROD_APP2_SSH — SSH only; no local API/Celery on runner host.
#
# Env:
#   PROD_PEER_SSH     — app-2 (legacy)
#   PROD_APP1_SSH     — app-1 (orchestrator)
#   PROD_APP2_SSH     — app-2 (orchestrator)
#   PROD_SSH_OPTS     — default BatchMode=yes
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="${REPO_ROOT:-/opt/mana-guruji/src/puja_platform}"
VENV_DIR="${VENV_DIR:-/opt/mana-guruji/venv}"
DEPLOY_COMPONENT="${DEPLOY_COMPONENT:-backend_only}"
GIT_REF="${GIT_REF:-origin/main}"

log() { echo "[prod_fleet_exec] $*"; }

run_local() {
  export REPO_ROOT VENV_DIR DEPLOY_COMPONENT GIT_REF PROD_BEAT_ON_THIS_HOST="${PROD_BEAT_ON_THIS_HOST:-1}"
  cd "$REPO_ROOT"
  chmod +x "${SCRIPT_DIR}/remote_production_deploy.sh"
  "${SCRIPT_DIR}/remote_production_deploy.sh"
}

run_remote() {
  local target="$1"
  local beat_on_peer="${2:-0}"
  local ssh_opts="${PROD_SSH_OPTS:--o BatchMode=yes -o StrictHostKeyChecking=accept-new}"
  # shellcheck disable=SC2086
  ssh ${ssh_opts} "$target" "
    set -euo pipefail
    export REPO_ROOT='${REPO_ROOT}' VENV_DIR='${VENV_DIR}' DEPLOY_COMPONENT='${DEPLOY_COMPONENT}' GIT_REF='${GIT_REF}'
    export PROD_BEAT_ON_THIS_HOST='${beat_on_peer}'
    cd \"\${REPO_ROOT}\" && chmod +x scripts/linux/remote_production_deploy.sh
    ./scripts/linux/remote_production_deploy.sh
  "
}

if [[ "${PROD_FLEET_ORCHESTRATOR:-0}" == "1" ]]; then
  : "${PROD_APP1_SSH:?PROD_APP1_SSH required when PROD_FLEET_ORCHESTRATOR=1}"
  log "Orchestrator mode — deploy only on app tier"
  if [[ "${PROD_PEER_REQUIRED:-0}" == "1" && -z "${PROD_APP2_SSH:-}" ]]; then
    log "WARN: PROD_PEER_REQUIRED=1 but PROD_APP2_SSH empty — single-app deploy (skip_peer or fix Vault)"
  fi
  if [[ -z "${PROD_APP2_SSH:-}" ]]; then
    log "Single app node — ${DEPLOY_COMPONENT} → ${PROD_APP1_SSH}"
    run_remote "$PROD_APP1_SSH" 1
    log "Fleet exec complete (orchestrator, single app)"
    exit 0
  fi
  if [[ "${PROD_ROLLING_PEER_FIRST:-1}" == "1" ]]; then
    log "Peer first — ${DEPLOY_COMPONENT} → ${PROD_APP2_SSH}"
    run_remote "$PROD_APP2_SSH" 0
    log "Primary app — ${DEPLOY_COMPONENT} → ${PROD_APP1_SSH} (beat enabled)"
    run_remote "$PROD_APP1_SSH" 1
  else
    run_remote "$PROD_APP1_SSH" 1
    run_remote "$PROD_APP2_SSH" 0
  fi
  log "Fleet exec complete (orchestrator)"
  exit 0
fi

if [[ "${PROD_PEER_REQUIRED:-0}" == "1" && -z "${PROD_PEER_SSH:-}" ]]; then
  log "ERROR: PROD_PEER_SSH required for component=${DEPLOY_COMPONENT} (or set skip_peer / PROD_PEER_REQUIRED=0)"
  exit 1
fi

if [[ -n "${PROD_PEER_SSH:-}" ]]; then
  if [[ "${PROD_ROLLING_PEER_FIRST:-1}" == "1" ]]; then
    log "Peer first — ${DEPLOY_COMPONENT}"
    run_remote "$PROD_PEER_SSH" 0
    log "Primary host — ${DEPLOY_COMPONENT}"
    run_local
  else
    log "Primary first — ${DEPLOY_COMPONENT}"
    run_local
    run_remote "$PROD_PEER_SSH" 0
  fi
else
  log "Single host — ${DEPLOY_COMPONENT}"
  run_local
fi

log "Fleet exec complete"