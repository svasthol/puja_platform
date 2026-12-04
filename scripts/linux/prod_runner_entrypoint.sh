#!/usr/bin/env bash
# Self-hosted prod runner (cache-1): sync GIT_REF → OCI Vault → export env → exec command.
# Not used by deploy-staging.yml or dev laptops.
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/mana-guruji/src/puja_platform}"
DEPLOY_SURFACE_FILE="${MANA_GURUJI_DEPLOY_SURFACE_FILE:-/etc/mana-guruji/deploy-surface.conf}"

if [[ -f "${DEPLOY_SURFACE_FILE}" ]]; then
  # shellcheck source=/dev/null
  set -a
  source "${DEPLOY_SURFACE_FILE}"
  set +a
fi
if [[ "${DEPLOY_SURFACE:-}" == "staging" ]]; then
  echo "[prod_runner_entrypoint] ERROR: DEPLOY_SURFACE=staging — use remote_staging_deploy.sh, not Vault entrypoint" >&2
  exit 1
fi
[[ "${PROD_FLEET_ORCHESTRATOR:-0}" == "1" ]] || {
  echo "[prod_runner_entrypoint] ERROR: PROD_FLEET_ORCHESTRATOR=1 required (prod cache-1 CI only)" >&2
  exit 1
}

cd "${REPO_ROOT}"

# Run sync in a subshell (not source) — git reset --hard must not truncate sourced script.
export REPO_ROOT GIT_REF="${GIT_REF:-origin/main}" DEPLOY_GIT_BRANCH="${DEPLOY_GIT_BRANCH:-deploy-production}"
bash "${REPO_ROOT}/scripts/linux/sync_deploy_git_ref.sh"

# shellcheck source=load_prod_orchestrator_from_vault.sh
source "${REPO_ROOT}/scripts/linux/load_prod_orchestrator_from_vault.sh"

if [[ "${PROD_SKIP_PEER:-0}" == "1" ]]; then
  export PROD_APP2_SSH=
fi

# git reset --hard clears +x; workflow chmod runs before sync — fix here.
# shellcheck source=ensure_prod_deploy_executable.sh
source "${REPO_ROOT}/scripts/linux/ensure_prod_deploy_executable.sh"

[[ $# -ge 1 ]] || {
  echo "[prod_runner_entrypoint] ERROR: missing command" >&2
  exit 1
}

# Exit 126 if we exec ./foo.sh without +x — always run deploy shells via bash.
case "$1" in
  *.sh)
    [[ -f "$1" ]] || { echo "[prod_runner_entrypoint] ERROR: not found: $1" >&2; exit 1; }
    exec bash "$@"
    ;;
  bash)
    exec "$@"
    ;;
  *)
    exec "$@"
    ;;
esac