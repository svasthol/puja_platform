#!/usr/bin/env bash
# Self-hosted prod runner (cache-1): OCI Vault → export env → exec deploy command.
# Not used by staging deploy-prod or dev laptops.
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/mana-guruji/src/puja_platform}"
cd "${REPO_ROOT}"

chmod +x scripts/linux/load_prod_orchestrator_from_vault.sh 2>/dev/null || true
# shellcheck source=load_prod_orchestrator_from_vault.sh
source scripts/linux/load_prod_orchestrator_from_vault.sh

if [[ "${PROD_SKIP_PEER:-0}" == "1" ]]; then
  export PROD_APP2_SSH=
fi

exec "$@"