#!/usr/bin/env bash
# Verify split Celery worker units (and optional beat) on an app node via SSH (cache-1 orchestrator).
set -euo pipefail

TARGET="${1:?opc@app-private-ip}"
EXPECT_BEAT="${2:-0}"  # 1 = mana-guruji-celery-beat must be active (app-1)
SSH_OPTS="${PROD_SSH_OPTS:--o BatchMode=yes -o StrictHostKeyChecking=accept-new}"

WORKERS=(
  mana-guruji-celery-worker-critical
  mana-guruji-celery-worker-money
  mana-guruji-celery-worker-notify
)

remote_check=$(cat <<'EOS'
set -euo pipefail
EXPECT_BEAT="__EXPECT_BEAT__"
WORKERS=(mana-guruji-celery-worker-critical mana-guruji-celery-worker-money mana-guruji-celery-worker-notify)
for u in "${WORKERS[@]}"; do
  if ! sudo systemctl is-active --quiet "$u"; then
    echo "CELERY_HEALTH_FAIL: ${u} not active"
    sudo systemctl status "$u" --no-pager || true
    exit 1
  fi
  echo "CELERY_HEALTH_OK: ${u}"
done
if [[ -f /etc/systemd/system/mana-guruji-celery-worker.service ]] \
  && sudo systemctl is-active --quiet mana-guruji-celery-worker 2>/dev/null; then
  echo "CELERY_HEALTH_FAIL: legacy mana-guruji-celery-worker is active alongside split workers (duplicate celery@ inspect)"
  sudo systemctl status mana-guruji-celery-worker --no-pager || true
  exit 1
fi
if [[ "$EXPECT_BEAT" == "1" ]]; then
  if ! sudo systemctl is-active --quiet mana-guruji-celery-beat; then
    echo "CELERY_HEALTH_FAIL: mana-guruji-celery-beat not active (required on app-1)"
    sudo systemctl status mana-guruji-celery-beat --no-pager || true
    exit 1
  fi
  echo "CELERY_HEALTH_OK: mana-guruji-celery-beat"
else
  if sudo systemctl is-active --quiet mana-guruji-celery-beat 2>/dev/null; then
    echo "CELERY_HEALTH_FAIL: mana-guruji-celery-beat must not run on peer node"
    exit 1
  fi
  echo "CELERY_HEALTH_OK: beat not active on peer (expected)"
fi
EOS
)
remote_check="${remote_check/__EXPECT_BEAT__/$EXPECT_BEAT}"

# shellcheck disable=SC2086
ssh ${SSH_OPTS} "$TARGET" bash -s <<<"$remote_check"
echo "[prod_ssh_celery_health] OK ${TARGET} (expect_beat=${EXPECT_BEAT})"