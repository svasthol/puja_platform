#!/usr/bin/env bash
# Idempotent: CREATE DATABASE Mana_Guruji + extensions via DATABASE_SUPERUSER_URL.
# Production CI only (db_provision_only). Staging/dev use local PG + bootstrap/migrate — not this script.
set -euo pipefail

if [[ "${DEPLOY_SURFACE:-}" == "staging" ]]; then
  echo "[prod_ensure_database] ERROR: not for staging — use api.env + bootstrap on stg-aio-1" >&2
  exit 1
fi

DB_NAME="${PROD_DB_NAME:-Mana_Guruji}"
URL="${DATABASE_SUPERUSER_URL:-}"

log() { echo "[prod_ensure_database] $*"; }

[[ -n "${URL}" ]] || { log "ERROR: DATABASE_SUPERUSER_URL not set"; exit 1; }

VENV_DIR="${VENV_DIR:-/opt/mana-guruji/venv}"
REPO_ROOT="${REPO_ROOT:-/opt/mana-guruji/src/puja_platform}"

if [[ -x "${VENV_DIR}/bin/python" ]]; then
  PYTHON="${VENV_DIR}/bin/python"
else
  PYTHON="$(command -v python3.12 || command -v python3)"
fi

export DATABASE_SUPERUSER_URL="${URL}" PROD_DB_NAME="${DB_NAME}"
"${PYTHON}" "${REPO_ROOT}/scripts/linux/prod_ensure_database.py"
log "OK — database ${DB_NAME} + extensions"