#!/usr/bin/env bash
# Build admin_ui on prod app node (:3000) — LB host rule admin.<domain>
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ADMIN_ENV="/etc/mana-guruji/admin.env"
UNITS_ONLY="${UNITS_ONLY:-0}"

if [[ "$(id -u)" -eq 0 ]]; then
  echo "Run as opc with sudo, not root."
  exit 1
fi

install_unit() {
  sudo cp "${REPO_ROOT}/deploy/systemd/mana-guruji-admin.service" /etc/systemd/system/mana-guruji-admin.service
  sudo systemctl daemon-reload
  sudo systemctl enable mana-guruji-admin
}

if [[ "$UNITS_ONLY" == "1" ]]; then
  install_unit
  exit 0
fi

chmod +x "${REPO_ROOT}/scripts/linux/ensure_node_ol9.sh"
"${REPO_ROOT}/scripts/linux/ensure_node_ol9.sh"

sudo mkdir -p /etc/mana-guruji
if [[ ! -f "$ADMIN_ENV" ]]; then
  if [[ -f "${REPO_ROOT}/deploy/env/production.admin.env.example" ]]; then
    sudo cp "${REPO_ROOT}/deploy/env/production.admin.env.example" "$ADMIN_ENV"
  else
    sudo cp "${REPO_ROOT}/deploy/env/staging.admin.env.example" "$ADMIN_ENV"
    echo "WARN: using staging admin.env example — set NEXT_PUBLIC_API_URL=https://api.<domain>/v1"
  fi
  sudo chown root:opc "$ADMIN_ENV"
  sudo chmod 640 "$ADMIN_ENV"
fi

cd "${REPO_ROOT}/admin_ui"
NEXT_PUBLIC_API_URL="$(grep -E '^[[:space:]]*NEXT_PUBLIC_API_URL=' "$ADMIN_ENV" | tail -1 | cut -d= -f2- | tr -d '[:space:]')"
if [[ -z "${NEXT_PUBLIC_API_URL}" ]]; then
  echo "ERROR: NEXT_PUBLIC_API_URL unset in ${ADMIN_ENV}"
  exit 1
fi
export NEXT_PUBLIC_API_URL
unset NODE_ENV
npm ci
npm run build
install_unit
sudo systemctl restart mana-guruji-admin
echo "install_admin (prod): OK — :3000 behind Flexible LB admin.<domain>"