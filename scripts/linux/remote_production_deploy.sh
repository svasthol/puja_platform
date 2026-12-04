#!/usr/bin/env bash
# Runs on prod app node via SSH, or on cache-1 runner for migrate-only (orchestrator).
# SSOT: spec/plans/PROD_DEPLOY_PIPELINE.md
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/mana-guruji/src/puja_platform}"
VENV_DIR="${VENV_DIR:-/opt/mana-guruji/venv}"
GIT_REF="${GIT_REF:-origin/main}"
DEPLOY_COMPONENT="${DEPLOY_COMPONENT:-full}"
RESTART_SERVICES="${RESTART_SERVICES:-1}"
PROD_BEAT_ON_THIS_HOST="${PROD_BEAT_ON_THIS_HOST:-1}"

RUN_PYTHON_BOOTSTRAP=0
RUN_DB_PROVISION=0
RUN_DB_BOOTSTRAP=0
RUN_MIGRATE=0
RUN_SYSTEMD_INSTALL=0
RUN_ADMIN_DEPLOY=0
RUN_API_RESTART=0
RUN_CELERY_RESTART=0

log() { echo "[remote_production_deploy] $*"; }

case "$DEPLOY_COMPONENT" in
  full)
    RUN_PYTHON_BOOTSTRAP=1 RUN_MIGRATE=1 RUN_ADMIN_DEPLOY=1
    RUN_API_RESTART=1 RUN_CELERY_RESTART=1
    ;;
  preflight_only)
    RESTART_SERVICES=0
  ;;
  db_migrate_only)
    RUN_MIGRATE=1
    RESTART_SERVICES=0
    ;;
  db_provision_only)
    RUN_DB_PROVISION=1
    RESTART_SERVICES=0
    ;;
  db_bootstrap_only)
    RUN_DB_BOOTSTRAP=1
    RESTART_SERVICES=0
    ;;
  backend_only)
    RUN_PYTHON_BOOTSTRAP=1
    RUN_API_RESTART=1
    ;;
  celery_only)
    # Sync git; pip only if requirements changed (cheap hash check via bootstrap script).
    RUN_PYTHON_BOOTSTRAP=1
    RUN_CELERY_RESTART=1
    ;;
  admin_only)
    RUN_ADMIN_DEPLOY=1
    ADMIN_FORCE_INSTALL=1
    RESTART_SERVICES=0
    ;;
  install_systemd)
    RUN_SYSTEMD_INSTALL=1
    RUN_API_RESTART=1
    RUN_CELERY_RESTART=1
    ;;
  *)
    log "ERROR: unknown DEPLOY_COMPONENT=${DEPLOY_COMPONENT}"
    exit 1
    ;;
esac

if [[ "$DEPLOY_COMPONENT" == "preflight_only" ]]; then
  log "preflight_only — no filesystem changes"
  exit 0
fi

cd "$REPO_ROOT"

log "git fetch + sync ${GIT_REF}"
git fetch origin
if git show-ref --verify --quiet "refs/remotes/${GIT_REF}"; then
  git checkout -f -B deploy-production "${GIT_REF}"
  git reset --hard "${GIT_REF}"
else
  git pull --ff-only origin "$(echo "$GIT_REF" | sed 's|origin/||')"
fi

DEPLOYED_SHA="$(git rev-parse HEAD)"
REMOTE_SHA="$(git rev-parse "${GIT_REF}")"
if [[ "$DEPLOYED_SHA" != "$REMOTE_SHA" ]]; then
  log "ERROR: HEAD != ${GIT_REF} after sync"
  exit 1
fi
log "deploy-production @ ${DEPLOYED_SHA} — $(git log -1 --oneline)"

chmod +x scripts/linux/*.sh scripts/migrate.sh scripts/bootstrap.sh 2>/dev/null || true

api_env="${API_ENV_FILE:-/etc/mana-guruji/api.env}"

if [[ "$RUN_PYTHON_BOOTSTRAP" == "1" ]]; then
  export VENV_DIR
  if [[ "$DEPLOY_COMPONENT" == "celery_only" ]]; then
    export INSTALL_SYSTEM=0
  else
    export INSTALL_SYSTEM="${INSTALL_SYSTEM:-0}"
  fi
  ./scripts/linux/bootstrap_python_runtime.sh
fi

if [[ "$RUN_DB_PROVISION" == "1" ]]; then
  export REPO_ROOT VENV_DIR
  ./scripts/linux/prod_ensure_database.sh
fi

if [[ "$RUN_DB_BOOTSTRAP" == "1" ]]; then
  export REPO_ROOT VENV_DIR
  if [[ -n "${DATABASE_ADMIN_URL:-}" ]]; then
    export DATABASE_URL="${DATABASE_ADMIN_URL}"
    log "bootstrap — DATABASE_ADMIN_URL from orchestrator env (Vault on cache-1)"
  elif [[ -f "$api_env" ]]; then
    # shellcheck source=/dev/null
    source "${REPO_ROOT}/scripts/linux/source_api_env.sh" "$api_env"
    export DATABASE_URL="${DATABASE_ADMIN_URL}"
    log "bootstrap — DATABASE_ADMIN_URL from ${api_env} (app node / legacy)"
  else
    log "ERROR: DATABASE_ADMIN_URL not set and ${api_env} missing"
    exit 1
  fi
  ./scripts/bootstrap.sh
fi

if [[ "$RUN_MIGRATE" == "1" ]]; then
  chmod +x scripts/linux/validate_prod_host_prereqs.sh 2>/dev/null || true
  export VENV_DIR DEPLOY_COMPONENT
  ./scripts/linux/validate_prod_host_prereqs.sh
  if [[ -n "${DATABASE_ADMIN_URL:-}" || -n "${DATABASE_MIGRATE_URL:-}" ]]; then
    export DATABASE_URL="${DATABASE_MIGRATE_URL:-${DATABASE_ADMIN_URL}}"
    export ENV_FILE="${ENV_FILE:-/tmp/mana-guruji-migrate.env}"
    printf 'DATABASE_URL=%s\n' "$DATABASE_URL" >"$ENV_FILE"
  elif [[ -f "$api_env" ]]; then
    export ENV_FILE="$api_env"
  else
    log "ERROR: ${api_env} missing and no DATABASE_ADMIN_URL in env — cannot migrate"
    exit 1
  fi
  export VENV_DIR
  ./scripts/migrate.sh
  log "post-migrate: check_tds_readiness --strict"
  "${VENV_DIR}/bin/python" scripts/check_tds_readiness.py --strict
fi

if [[ "$RUN_SYSTEMD_INSTALL" == "1" ]]; then
  chmod +x deploy/production/install_systemd.sh deploy/production/install_admin.sh
  ./deploy/production/install_systemd.sh
  UNITS_ONLY=1 ./deploy/production/install_admin.sh || true
fi

if [[ "$RUN_ADMIN_DEPLOY" == "1" ]]; then
  chmod +x deploy/production/install_admin.sh scripts/linux/ensure_node_ol9.sh
  if [[ -f /etc/mana-guruji/admin.env ]] || [[ "${ADMIN_FORCE_INSTALL:-0}" == "1" ]]; then
    ./deploy/production/install_admin.sh
  else
    log "SKIP admin: no /etc/mana-guruji/admin.env"
    exit 1
  fi
fi

restart_api() {
  if systemctl list-unit-files | grep -qF mana-guruji-api.service; then
    sudo systemctl restart mana-guruji-api
  else
    log "ERROR: mana-guruji-api.service not installed — run install_systemd"
    exit 1
  fi
}

restart_celery() {
  local restarted=0
  for u in mana-guruji-celery-worker-critical mana-guruji-celery-worker-money mana-guruji-celery-worker-notify; do
    if systemctl list-unit-files | grep -qF "${u}.service"; then
      sudo systemctl restart "$u"
      restarted=1
    fi
  done
  if [[ "$restarted" == "0" ]] && systemctl list-unit-files | grep -qF mana-guruji-celery-worker.service; then
    log "Using legacy single celery worker unit (must include reconcile queue)"
    sudo systemctl restart mana-guruji-celery-worker
    restarted=1
  fi
  if [[ "$restarted" == "0" ]]; then
    log "ERROR: no Celery worker units installed — run install_systemd"
    exit 1
  fi
  if [[ "$PROD_BEAT_ON_THIS_HOST" == "1" ]]; then
    if systemctl list-unit-files | grep -qF mana-guruji-celery-beat.service; then
      sudo systemctl restart mana-guruji-celery-beat
    else
      log "WARN: mana-guruji-celery-beat not installed on this host (expected on app-1 only)"
    fi
  fi
}

is_app_runtime_host() {
  systemctl list-unit-files 2>/dev/null | grep -qF mana-guruji-api.service
}

if [[ "$RUN_API_RESTART" == "1" ]]; then
  if is_app_runtime_host; then
    restart_api
  else
    log "SKIP API restart — not an app runtime host (use prod_fleet_exec orchestrator)"
  fi
fi

if [[ "$RUN_CELERY_RESTART" == "1" ]]; then
  if is_app_runtime_host; then
    restart_celery
  else
    log "SKIP Celery restart — not an app runtime host"
  fi
fi

if [[ "$RESTART_SERVICES" == "1" ]] && [[ "$RUN_API_RESTART" == "0" ]] && [[ "$RUN_CELERY_RESTART" == "0" ]]; then
  if is_app_runtime_host; then
    restart_api
    restart_celery
  fi
fi

if command -v python >/dev/null 2>&1 || [[ -x "${VENV_DIR}/bin/python" ]]; then
  if [[ -f "$api_env" ]] && [[ "${RUN_MIGRATE}" == "1" || "${DEPLOY_COMPONENT}" == "full" ]]; then
    set +e
  "${VENV_DIR}/bin/python" scripts/validate_api_env.py "$api_env" 2>/dev/null || log "WARN: validate_api_env (add --strict-prod when implemented)"
    set -e
  fi
fi

log "Done — component=${DEPLOY_COMPONENT}"