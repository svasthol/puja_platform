#!/usr/bin/env bash
# Wait until Celery inspect sees critical/money/notify queue consumers (prod deploy).
set -euo pipefail

TARGET="${1:?opc@app-private-ip}"
SSH_OPTS="${PROD_SSH_OPTS:--o BatchMode=yes -o StrictHostKeyChecking=accept-new}"
VENV_PY="${PROD_VENV_PY:-/opt/mana-guruji/venv/bin/python}"
REPO_ROOT="${PROD_REPO_DIR:-/opt/mana-guruji/src/puja_platform}"
MAX_ATTEMPTS="${PROD_CELERY_INSPECT_WAIT_ATTEMPTS:-36}"
SLEEP_SEC="${PROD_CELERY_INSPECT_WAIT_SLEEP:-5}"

PROD_PEER_REQUIRED="${PROD_PEER_REQUIRED:-1}"

# shellcheck disable=SC2086
ssh ${SSH_OPTS} "$TARGET" bash -s "$VENV_PY" "$REPO_ROOT" "$MAX_ATTEMPTS" "$SLEEP_SEC" "$PROD_PEER_REQUIRED" <<'REMOTE'
set -euo pipefail
VENV_PY="$1"
REPO_ROOT="$2"
MAX_ATTEMPTS="$3"
SLEEP_SEC="$4"
PROD_PEER_REQUIRED="$5"
API_ENV=/etc/mana-guruji/api.env
EMIT="${REPO_ROOT}/scripts/linux/emit_api_env_exports.py"
cd "$REPO_ROOT"
export PYTHONPATH="$REPO_ROOT"

if [[ ! -x "$VENV_PY" ]] || [[ ! -f "$EMIT" ]]; then
  echo "missing venv or emit_api_env_exports.py" >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source <(sudo "$VENV_PY" "$EMIT" "$API_ENV")
set +a

for attempt in $(seq 1 "$MAX_ATTEMPTS"); do
  if "$VENV_PY" - "$PROD_PEER_REQUIRED" <<'PY'
import os
import sys
from app.services.celery_health import assess_split_worker_fleet_deploy

peer = sys.argv[1]
min_workers = 6 if peer == "1" else 3
report = assess_split_worker_fleet_deploy(min_fleet_workers=min_workers)
print(
    "CELERY_DESTS",
    report["dests"],
    "roles",
    report["roles"],
    "legacy",
    report["legacy_nodenames"],
    "queues_inspect",
    report["active_queues_seen"],
    "ok=",
    report["ready"],
    flush=True,
)
if not report["ready"]:
    print("CELERY_REASONS", report["reasons"], flush=True)
sys.exit(0 if report["ready"] else 1)
PY
  then
    echo "CELERY_ROLES_OK attempt=${attempt}"
    exit 0
  fi
  sleep "$SLEEP_SEC"
done
echo "CELERY_ROLES_TIMEOUT after ${MAX_ATTEMPTS} attempts" >&2
exit 1
REMOTE

echo "[prod_wait_celery_roles] OK ${TARGET}"