#!/usr/bin/env bash
# Wait until Celery inspect sees critical/money/notify queue consumers (prod deploy).
set -euo pipefail

TARGET="${1:?opc@app-private-ip}"
SSH_OPTS="${PROD_SSH_OPTS:--o BatchMode=yes -o StrictHostKeyChecking=accept-new}"
VENV_PY="${PROD_VENV_PY:-/opt/mana-guruji/venv/bin/python}"
REPO_ROOT="${PROD_REPO_DIR:-/opt/mana-guruji/src/puja_platform}"
MAX_ATTEMPTS="${PROD_CELERY_INSPECT_WAIT_ATTEMPTS:-36}"
SLEEP_SEC="${PROD_CELERY_INSPECT_WAIT_SLEEP:-5}"

# shellcheck disable=SC2086
ssh ${SSH_OPTS} "$TARGET" bash -s "$VENV_PY" "$REPO_ROOT" "$MAX_ATTEMPTS" "$SLEEP_SEC" <<'REMOTE'
set -euo pipefail
VENV_PY="$1"
REPO_ROOT="$2"
MAX_ATTEMPTS="$3"
SLEEP_SEC="$4"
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
  if "$VENV_PY" - <<'PY'
import sys
from app.services.celery_health import (
    discover_split_worker_destinations,
    fleet_split_worker_roles,
)

dests = discover_split_worker_destinations()
roles = fleet_split_worker_roles()
need = ("critical", "money", "notify")
ok = all(roles[r] for r in need)
print("CELERY_DESTS", dests, "roles", roles, "ok=", ok, flush=True)
if not ok and not dests:
    from app.workers.celery_app import celery_app

    try:
        insp = celery_app.control.inspect(timeout=8.0)
        ping = (insp.ping() if insp else None) or {}
    except Exception:
        ping = {}
    legacy = sorted(k for k in ping if k.startswith("celery@"))
    if legacy:
        print(
            "CELERY_HINT: workers still register as",
            legacy,
            "— /etc/systemd/system/mana-guruji-celery-worker-*.service missing -n critical|money|notify; "
            "re-run full/celery deploy (syncs units) or: sudo cp deploy/systemd/mana-guruji-celery-worker-*.service /etc/systemd/system/ "
            "&& sudo systemctl daemon-reload && restart split workers on both app nodes",
            flush=True,
        )
    else:
        print("CELERY_HINT: no split workers in ping — check broker env and worker units on app nodes", flush=True)
sys.exit(0 if ok else 1)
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