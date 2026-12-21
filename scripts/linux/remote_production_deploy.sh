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
DID_SYSTEMD_INSTALL=0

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
    RUN_PYTHON_BOOTSTRAP=1 RUN_MIGRATE=1
    RESTART_SERVICES=0
    ;;
  db_provision_only)
    RUN_PYTHON_BOOTSTRAP=1 RUN_DB_PROVISION=1
    RESTART_SERVICES=0
    ;;
  db_bootstrap_only)
    RUN_PYTHON_BOOTSTRAP=1 RUN_DB_BOOTSTRAP=1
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

export DEPLOY_GIT_BRANCH="${DEPLOY_GIT_BRANCH:-deploy-production}"
bash "${REPO_ROOT}/scripts/linux/sync_deploy_git_ref.sh"

api_env="${API_ENV_FILE:-/etc/mana-guruji/api.env}"

if [[ "$RUN_PYTHON_BOOTSTRAP" == "1" ]]; then
  export VENV_DIR
  case "$DEPLOY_COMPONENT" in
    db_provision_only|db_bootstrap_only|db_migrate_only|celery_only)
      export INSTALL_SYSTEM=0
      ;;
    *)
      export INSTALL_SYSTEM="${INSTALL_SYSTEM:-0}"
      ;;
  esac
  log "venv + requirements (bootstrap_python_runtime) before DB/app work"
  bash scripts/linux/bootstrap_python_runtime.sh
fi

if [[ "$RUN_DB_PROVISION" == "1" ]]; then
  export REPO_ROOT VENV_DIR DEPLOY_COMPONENT
  bash scripts/linux/validate_prod_host_prereqs.sh
  bash scripts/linux/prod_ensure_database.sh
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
  bash scripts/bootstrap.sh
fi

if [[ "$RUN_MIGRATE" == "1" ]]; then
  chmod +x scripts/linux/validate_prod_host_prereqs.sh 2>/dev/null || true
  export VENV_DIR DEPLOY_COMPONENT
  bash scripts/linux/validate_prod_host_prereqs.sh
  if [[ -n "${DATABASE_ADMIN_URL:-}" || -n "${DATABASE_MIGRATE_URL:-}" ]]; then
    export DATABASE_URL="${DATABASE_MIGRATE_URL:-${DATABASE_ADMIN_URL}}"
    export ENV_FILE="${ENV_FILE:-/tmp/mana-guruji-migrate.env}"
    {
      printf 'DATABASE_MIGRATE_URL=%s\n' "${DATABASE_MIGRATE_URL:-$DATABASE_URL}"
      printf 'DATABASE_ADMIN_URL=%s\n' "${DATABASE_ADMIN_URL:-$DATABASE_URL}"
    } >"$ENV_FILE"
  elif [[ -f "$api_env" ]]; then
    export ENV_FILE="$api_env"
  else
    log "ERROR: ${api_env} missing and no DATABASE_ADMIN_URL in env — cannot migrate"
    exit 1
  fi
  export VENV_DIR
  bash scripts/migrate.sh
  log "post-migrate: check_tds_readiness --strict"
  "${VENV_DIR}/bin/python" scripts/check_tds_readiness.py --strict
fi

if [[ "$RUN_SYSTEMD_INSTALL" == "1" ]]; then
  chmod +x deploy/production/install_systemd.sh deploy/production/install_admin.sh
  bash deploy/production/install_systemd.sh
  UNITS_ONLY=1 bash deploy/production/install_admin.sh || true
  DID_SYSTEMD_INSTALL=1
  RUN_API_RESTART=0
  RUN_CELERY_RESTART=0
fi

if [[ "$RUN_ADMIN_DEPLOY" == "1" ]]; then
  chmod +x deploy/production/install_admin.sh scripts/linux/ensure_node_ol9.sh
  if [[ -f /etc/mana-guruji/admin.env ]] || [[ "${ADMIN_FORCE_INSTALL:-0}" == "1" ]]; then
    bash deploy/production/install_admin.sh
  else
    log "SKIP admin: no /etc/mana-guruji/admin.env"
    exit 1
  fi
fi

systemd_unit_installed() {
  # Prefer on-disk unit path — list-unit-files | grep can false-negative under opc+pipefail on OL9.
  local u="$1"
  [[ -f "/etc/systemd/system/${u}.service" ]] && return 0
  systemctl list-unit-files --no-legend --no-pager 2>/dev/null | grep -qF "${u}.service"
}

restart_api() {
  if systemd_unit_installed mana-guruji-api; then
    sudo systemctl restart mana-guruji-api
  else
    log "ERROR: mana-guruji-api.service not installed — run install_systemd"
    exit 1
  fi
}

assert_systemd_active() {
  local u="$1"
  if ! sudo systemctl is-active --quiet "$u"; then
    log "ERROR: ${u} is not active after restart"
    sudo systemctl status "$u" --no-pager || true
    sudo journalctl -u "$u" -n 40 --no-pager || true
    return 1
  fi
  return 0
}

sync_celery_systemd_units() {
  # celery_only pulls git but used to skip copying units — stale ExecStart leaves all
  # workers as default nodename celery@<host> (DuplicateNodenameWarning, broken role inspect).
  local src="${REPO_ROOT}/deploy/systemd"
  local copied=0 u
  for u in mana-guruji-celery-worker-critical mana-guruji-celery-worker-money mana-guruji-celery-worker-notify mana-guruji-celery-beat; do
    if [[ -f "${src}/${u}.service" ]]; then
      if [[ ! -f "/etc/systemd/system/${u}.service" ]] \
        || ! sudo cmp -s "${src}/${u}.service" "/etc/systemd/system/${u}.service"; then
        sudo cp "${src}/${u}.service" "/etc/systemd/system/${u}.service"
        copied=1
        log "Synced ${u}.service from repo"
      fi
    fi
  done
  if [[ "$copied" == "1" ]]; then
    sudo systemctl daemon-reload
  fi
}

disable_legacy_celery_when_split_installed() {
  local split=0 u
  for u in mana-guruji-celery-worker-critical mana-guruji-celery-worker-money mana-guruji-celery-worker-notify; do
    if systemd_unit_installed "$u"; then
      split=1
      break
    fi
  done
  if [[ "$split" != "1" ]] || ! systemd_unit_installed mana-guruji-celery-worker; then
    return 0
  fi
  if sudo systemctl is-active --quiet mana-guruji-celery-worker 2>/dev/null; then
    log "Stopping legacy mana-guruji-celery-worker (split workers are SSOT; avoids celery@ duplicate inspect)"
    sudo systemctl stop mana-guruji-celery-worker || true
  fi
  if sudo systemctl is-enabled --quiet mana-guruji-celery-worker 2>/dev/null; then
    sudo systemctl disable mana-guruji-celery-worker || true
    log "Disabled legacy mana-guruji-celery-worker unit"
  fi
}

restart_celery() {
  sync_celery_systemd_units
  disable_legacy_celery_when_split_installed
  local restarted=0
  local units=()
  for u in mana-guruji-celery-worker-critical mana-guruji-celery-worker-money mana-guruji-celery-worker-notify; do
    if systemd_unit_installed "$u"; then
      sudo systemctl restart "$u"
      units+=("$u")
      restarted=1
    fi
  done
  if [[ "$restarted" == "0" ]] && systemd_unit_installed mana-guruji-celery-worker; then
    log "Using legacy single celery worker unit (must include reconcile queue)"
    sudo systemctl restart mana-guruji-celery-worker
    units+=(mana-guruji-celery-worker)
    restarted=1
  fi
  if [[ "$restarted" == "0" ]]; then
    log "ERROR: no Celery worker units installed — run install_systemd"
    exit 1
  fi
  local u
  for u in "${units[@]}"; do
    assert_systemd_active "$u"
  done
  if [[ "$PROD_BEAT_ON_THIS_HOST" == "1" ]]; then
    if systemd_unit_installed mana-guruji-celery-beat; then
      sudo systemctl restart mana-guruji-celery-beat
      assert_systemd_active mana-guruji-celery-beat
    else
      log "WARN: mana-guruji-celery-beat not installed on this host (expected on app-1 only)"
    fi
  fi
}

is_app_runtime_host() {
  systemd_unit_installed mana-guruji-api
}

if [[ "$DID_SYSTEMD_INSTALL" == "1" ]]; then
  log "post-install_systemd: restart API + Celery on this host"
  restart_api
  restart_celery
fi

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