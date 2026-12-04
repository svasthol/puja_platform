#!/usr/bin/env bash
# Production only (cache-1 runner): load deploy orchestrator env from OCI Vault.
# Staging and dev laptops must NOT use this — use GitHub staging secrets or local .env.
# SSOT: spec/plans/PROD_VAULT_DEPLOY_OPS_LAYMAN.md
set -euo pipefail

log() { echo "[load_prod_orchestrator_from_vault] $*"; }

if [[ "${MANA_GURUJI_SKIP_VAULT_LOAD:-0}" == "1" ]]; then
  log "SKIP — MANA_GURUJI_SKIP_VAULT_LOAD=1"
  return 0 2>/dev/null || exit 0
fi

SURFACE_FILE="${MANA_GURUJI_DEPLOY_SURFACE_FILE:-/etc/mana-guruji/deploy-surface.conf}"
if [[ -f "${SURFACE_FILE}" ]]; then
  # shellcheck source=/dev/null
  set -a
  source "${SURFACE_FILE}"
  set +a
fi
if [[ "${DEPLOY_SURFACE:-}" == "staging" ]]; then
  log "ERROR: OCI Vault orchestrator is production cache-1 only — staging uses api.env + STAGING_* secrets"
  exit 1
fi

REPO_ROOT="${REPO_ROOT:-/opt/mana-guruji/src/puja_platform}"
POINTER="${PROD_VAULT_POINTER_FILE:-/etc/mana-guruji/vault-deploy.conf}"
VENV_DIR="${VENV_DIR:-/opt/mana-guruji/venv}"

if [[ -f "${POINTER}" ]]; then
  # shellcheck source=/dev/null
  set -a
  source "${POINTER}"
  set +a
fi

SECRET_OCID="${PROD_VAULT_SECRET_OCID:-}"
if [[ -z "${SECRET_OCID}" && -n "${PROD_VAULT_SECRET_NAME:-}" && -n "${PROD_VAULT_COMPARTMENT_OCID:-}" ]]; then
  OCI_BIN="$(command -v oci || true)"
  [[ -n "${OCI_BIN}" ]] || { log "ERROR: oci CLI not found"; exit 1; }
  SECRET_OCID="$("${OCI_BIN}" vault secret list \
    --compartment-id "${PROD_VAULT_COMPARTMENT_OCID}" \
    --auth instance_principal \
    --all \
    --query "data[?\"secret-name\"=='${PROD_VAULT_SECRET_NAME}'].id | [0]" \
    --raw-output)"
fi

if [[ -z "${SECRET_OCID}" || "${SECRET_OCID}" == "null" ]]; then
  log "ERROR: set PROD_VAULT_SECRET_OCID in ${POINTER} (or NAME + COMPARTMENT_OCID)"
  exit 1
fi

OCI_BIN="$(command -v oci || true)"
[[ -n "${OCI_BIN}" ]] || { log "ERROR: oci CLI not found — install in ${VENV_DIR} (see PROD_VAULT_DEPLOY_OPS_LAYMAN.md)"; exit 1; }

# GitHub Actions runner user often cannot write under /run — prefer RUNNER_TEMP or /tmp.
_vault_tmpdir() {
  local d
  for d in "${MANA_GURUJI_VAULT_TMPDIR:-}" "${RUNNER_TEMP:-}" "${TMPDIR:-}" /tmp; do
    [[ -n "$d" && -d "$d" && -w "$d" ]] && { echo "$d"; return; }
  done
  echo /tmp
}
TMP_DIR="$(_vault_tmpdir)"
TMP="$(mktemp "${TMP_DIR}/mana-guruji-vault-orchestrator.XXXXXX.env")"
chmod 600 "${TMP}"
cleanup() { rm -f "${TMP}"; }
trap cleanup EXIT

if ! "${OCI_BIN}" secrets secret-bundle get \
  --secret-id "${SECRET_OCID}" \
  --stage CURRENT \
  --auth instance_principal \
  --query 'data."secret-bundle-content".content' \
  --raw-output | base64 -d >"${TMP}"; then
  log "ERROR: secret-bundle get failed — check IAM dynamic group + policy on cache-1"
  exit 1
fi

EMIT="${REPO_ROOT}/scripts/linux/emit_api_env_exports.py"
[[ -f "${EMIT}" ]] || { log "ERROR: missing ${EMIT} — sync repo at ${REPO_ROOT}"; exit 1; }

if [[ -x "${VENV_DIR}/bin/python" ]]; then
  PYTHON="${VENV_DIR}/bin/python"
else
  PYTHON="$(command -v python3.12 || command -v python3)"
fi

set -a
# shellcheck source=/dev/null
source <("${PYTHON}" "${EMIT}" "${TMP}")
set +a

log "OK — orchestrator env loaded from Vault (keys only in logs)"
for k in PROD_APP1_SSH PROD_APP2_SSH DATABASE_ADMIN_URL DATABASE_MIGRATE_URL DATABASE_SUPERUSER_URL; do
  if [[ -n "${!k:-}" ]]; then
    log "  set ${k}"
  fi
done