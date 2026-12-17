#!/usr/bin/env bash
# Build telugu-panchangam-app on prod app node (:3001) — run on app-1 AND app-2.
# API on each host should use PANCHANGAM_VENDOR_URL=http://127.0.0.1:3001/api/panchangam
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APP_DIR="${REPO_ROOT}/telugu-panchangam-app"
UNITS_ONLY="${UNITS_ONLY:-0}"

if [[ "$(id -u)" -eq 0 ]]; then
  echo "Run as opc with sudo, not root."
  exit 1
fi

install_unit() {
  sudo cp "${REPO_ROOT}/deploy/systemd/mana-guruji-panchangam.service" \
    /etc/systemd/system/mana-guruji-panchangam.service
  sudo systemctl daemon-reload
  sudo systemctl enable mana-guruji-panchangam
}

if [[ ! -f "$APP_DIR/package.json" ]]; then
  echo "ERROR: missing ${APP_DIR}/package.json"
  exit 1
fi

if [[ "$UNITS_ONLY" == "1" ]]; then
  install_unit
  exit 0
fi

chmod +x "${REPO_ROOT}/scripts/linux/ensure_node_ol9.sh"
"${REPO_ROOT}/scripts/linux/ensure_node_ol9.sh"

cd "$APP_DIR"
npm ci
npm run build
install_unit
sudo systemctl restart mana-guruji-panchangam

if ! sudo systemctl is-active --quiet mana-guruji-panchangam; then
  echo "ERROR: mana-guruji-panchangam not active" >&2
  sudo systemctl status mana-guruji-panchangam --no-pager || true
  sudo journalctl -u mana-guruji-panchangam -n 40 --no-pager || true
  exit 1
fi

echo "install_panchangam (prod): OK — :3001 (curl http://127.0.0.1:3001/api/panchangam?date=$(date +%F)&lat=17.385&lng=78.486&tz=Asia/Kolkata&lang=en)"