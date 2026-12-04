#!/usr/bin/env bash
# After git reset --hard, .sh files are often mode 644 — restore execute for deploy (cache-1 + app SSH).
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/mana-guruji/src/puja_platform}"

chmod +x "${REPO_ROOT}/scripts/linux/"*.sh 2>/dev/null || true
chmod +x "${REPO_ROOT}/scripts/migrate.sh" "${REPO_ROOT}/scripts/bootstrap.sh" 2>/dev/null || true
chmod +x "${REPO_ROOT}/deploy/production/"*.sh 2>/dev/null || true