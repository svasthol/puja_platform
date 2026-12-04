#!/usr/bin/env bash
# Fail fast before prod deploy touches DB or restarts units.
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/mana-guruji/src/puja_platform}"
VENV_DIR="${VENV_DIR:-/opt/mana-guruji/venv}"
API_ENV="${API_ENV_FILE:-/etc/mana-guruji/api.env}"
DEPLOY_COMPONENT="${DEPLOY_COMPONENT:-}"

log() { echo "[validate_prod_host_prereqs] $*"; }

[[ -d "$REPO_ROOT/.git" ]] || { log "ERROR: no git repo at ${REPO_ROOT}"; exit 1; }
[[ -x "${VENV_DIR}/bin/python" ]] || { log "ERROR: venv missing at ${VENV_DIR}"; exit 1; }

needs_db_urls=0
case "${DEPLOY_COMPONENT}" in
  db_provision_only)
    if [[ -z "${DATABASE_SUPERUSER_URL:-}" ]]; then
      log "ERROR: DATABASE_SUPERUSER_URL not set (prod Vault on cache-1)"
      exit 1
    fi
    export DEPLOY_COMPONENT
    "${VENV_DIR}/bin/python" "${REPO_ROOT}/scripts/linux/validate_prod_fleet_db_url.py"
    log "OK — db_provision_only"
    exit 0
    ;;
  db_migrate_only|db_bootstrap_only|full)
    needs_db_urls=1
    ;;
esac

if [[ "$needs_db_urls" == "1" ]]; then
  if [[ -n "${DATABASE_MIGRATE_URL:-}" || -n "${DATABASE_ADMIN_URL:-}" ]]; then
    log "OK — migrate URLs from workflow env (orchestrator host)"
  elif [[ -f "$API_ENV" ]]; then
    # shellcheck source=/dev/null
    source "${REPO_ROOT}/scripts/linux/source_api_env.sh" "$API_ENV"
    if [[ -z "${DATABASE_MIGRATE_URL:-}" && -z "${DATABASE_ADMIN_URL:-}" ]]; then
      log "ERROR: set DATABASE_MIGRATE_URL or DATABASE_ADMIN_URL in ${API_ENV}"
      exit 1
    fi
  else
    log "ERROR: ${API_ENV} missing and no DATABASE_MIGRATE_URL/DATABASE_ADMIN_URL in env"
    exit 1
  fi
fi

log "OK — component=${DEPLOY_COMPONENT}"