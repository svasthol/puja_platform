#!/usr/bin/env bash
# After git reset --hard, .sh files are often mode 644 — restore execute for deploy (cache-1 + app SSH).
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/mana-guruji/src/puja_platform}"

# Self-hosted clones checked out on Windows may have CRLF — breaks source/bash on Linux.
find "${REPO_ROOT}/scripts/linux" -maxdepth 1 -name '*.sh' -exec sed -i 's/\r$//' {} + 2>/dev/null || true
sed -i 's/\r$//' "${REPO_ROOT}/scripts/migrate.sh" "${REPO_ROOT}/scripts/bootstrap.sh" 2>/dev/null || true

chmod +x "${REPO_ROOT}/scripts/linux/"*.sh 2>/dev/null || true
chmod +x "${REPO_ROOT}/scripts/migrate.sh" "${REPO_ROOT}/scripts/bootstrap.sh" 2>/dev/null || true
chmod +x "${REPO_ROOT}/deploy/production/"*.sh 2>/dev/null || true