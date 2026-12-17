#!/usr/bin/env bash
# Staging: same as production/install_panchangam.sh (colocated on app-1 / app-2).
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
exec "${REPO_ROOT}/deploy/production/install_panchangam.sh"