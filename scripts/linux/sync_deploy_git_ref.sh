#!/usr/bin/env bash
# Pin REPO_ROOT to GIT_REF for CI/orchestrator steps (before running scripts from that ref).
# Staging uses branch name deploy-staging; production uses deploy-production.
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/mana-guruji/src/puja_platform}"
GIT_REF="${GIT_REF:-origin/main}"
DEPLOY_GIT_BRANCH="${DEPLOY_GIT_BRANCH:-deploy-production}"

log() { echo "[sync_deploy_git_ref] $*"; }

if [[ "${MANA_GURUJI_SKIP_GIT_SYNC:-0}" == "1" ]]; then
  log "SKIP — MANA_GURUJI_SKIP_GIT_SYNC=1"
  return 0 2>/dev/null || exit 0
fi

[[ -d "${REPO_ROOT}/.git" ]] || { log "ERROR: no git repo at ${REPO_ROOT}"; exit 1; }

cd "${REPO_ROOT}"

log "git fetch + sync ${GIT_REF} → branch ${DEPLOY_GIT_BRANCH}"
git fetch origin
if git show-ref --verify --quiet "refs/remotes/${GIT_REF}"; then
  git checkout -f -B "${DEPLOY_GIT_BRANCH}" "${GIT_REF}"
  git reset --hard "${GIT_REF}"
else
  git pull --ff-only origin "$(echo "${GIT_REF}" | sed 's|origin/||')"
fi

DEPLOYED_SHA="$(git rev-parse HEAD)"
REMOTE_SHA="$(git rev-parse "${GIT_REF}")"
if [[ "${DEPLOYED_SHA}" != "${REMOTE_SHA}" ]]; then
  log "ERROR: HEAD (${DEPLOYED_SHA}) != ${GIT_REF} (${REMOTE_SHA}) after sync"
  exit 1
fi
log "OK @ ${DEPLOYED_SHA} — $(git log -1 --oneline)"

if [[ -f "${REPO_ROOT}/scripts/linux/ensure_prod_deploy_executable.sh" ]]; then
  # shellcheck source=ensure_prod_deploy_executable.sh
  source "${REPO_ROOT}/scripts/linux/ensure_prod_deploy_executable.sh"
fi