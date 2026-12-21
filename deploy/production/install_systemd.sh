#!/usr/bin/env bash
# Install prod API + split Celery workers + beat + admin unit files.
set -euo pipefail
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
sudo mkdir -p /etc/mana-guruji
for u in \
  mana-guruji-api \
  mana-guruji-celery-worker-critical \
  mana-guruji-celery-worker-money \
  mana-guruji-celery-worker-notify \
  mana-guruji-celery-beat \
  mana-guruji-admin; do
  sudo cp "${REPO_ROOT}/deploy/systemd/${u}.service" "/etc/systemd/system/${u}.service"
done
sudo systemctl daemon-reload
# --now: enabled alone does not start units; deploy health and LB /health depend on workers + API running.
sudo systemctl enable --now \
  mana-guruji-api \
  mana-guruji-celery-worker-critical \
  mana-guruji-celery-worker-money \
  mana-guruji-celery-worker-notify
for u in mana-guruji-api \
  mana-guruji-celery-worker-critical \
  mana-guruji-celery-worker-money \
  mana-guruji-celery-worker-notify; do
  if ! sudo systemctl is-active --quiet "$u"; then
    echo "install_systemd (prod): ERROR ${u} not active after enable --now" >&2
    sudo systemctl status "$u" --no-pager || true
    sudo journalctl -u "$u" -n 30 --no-pager || true
    exit 1
  fi
done
if [[ -f /etc/systemd/system/mana-guruji-celery-worker.service ]]; then
  sudo systemctl disable --now mana-guruji-celery-worker 2>/dev/null || true
  echo "install_systemd (prod): disabled legacy mana-guruji-celery-worker (use split critical/money/notify)."
fi
echo "install_systemd (prod): API + 3 Celery workers enabled and started (verified active)."
echo "Beat: enable/start on ONE host only (default app-1): sudo systemctl enable --now mana-guruji-celery-beat"
echo "Admin: after admin.env exists: ./deploy/production/install_admin.sh"