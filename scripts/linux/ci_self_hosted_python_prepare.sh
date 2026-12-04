#!/usr/bin/env bash
# Self-hosted OL9 ARM runners: use /opt/mana-guruji/venv only — never actions/setup-python.
# Called from deploy-prod.yml (and optionally staging self-hosted jobs).
set -euo pipefail

REPO_ROOT="${REPO_ROOT:-/opt/mana-guruji/src/puja_platform}"
VENV_DIR="${VENV_DIR:-/opt/mana-guruji/venv}"

if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
  echo "[ci_self_hosted_python_prepare] ERROR: missing ${VENV_DIR}/bin/python" >&2
  echo "  On cache-1: bash scripts/linux/bootstrap_python_runtime.sh (INSTALL_SYSTEM=0)" >&2
  exit 1
fi

cd "${REPO_ROOT}"
export INSTALL_SYSTEM="${INSTALL_SYSTEM:-0}"
bash scripts/linux/bootstrap_python_runtime.sh
echo "[ci_self_hosted_python_prepare] OK ${VENV_DIR}/bin/python"