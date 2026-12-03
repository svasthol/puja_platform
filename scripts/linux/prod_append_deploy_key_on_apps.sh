#!/usr/bin/env bash
# G2 — add cache deploy public key to app-1 / app-2 authorized_keys (keys are immutable via OCI API).
#
# Prereq on cache-1:
#   1) ~/.ssh/id_ed25519_prod_deploy.pub exists
#   2) One-time laptop bootstrap key: ~/.ssh/id_laptop_bootstrap (chmod 600) — copy from Windows id_ed25519
#      Delete after success: rm -f ~/.ssh/id_laptop_bootstrap
#
# Usage on cache-1:
#   cd /opt/mana-guruji/src/puja_platform
#   chmod +x scripts/linux/prod_append_deploy_key_on_apps.sh
#   ./scripts/linux/prod_append_deploy_key_on_apps.sh
set -euo pipefail

BOOT="${HOME}/.ssh/id_laptop_bootstrap"
PUB="${HOME}/.ssh/id_ed25519_prod_deploy.pub"
APPS=(10.50.1.167 10.50.1.207)

if [[ ! -f "$PUB" ]]; then
  echo "Missing $PUB — run ssh-keygen on cache-1 first." >&2
  exit 1
fi
if [[ ! -f "$BOOT" ]]; then
  echo "Missing $BOOT — copy your laptop private key here once (chmod 600), then re-run." >&2
  echo "  Windows: Get-Content \$env:USERPROFILE\\.ssh\\id_ed25519" >&2
  exit 1
fi
chmod 600 "$BOOT"

line="$(tr -d '\r' <"$PUB")"
ssh_opts=(-i "$BOOT" -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=15)

for ip in "${APPS[@]}"; do
  echo "==> app @ $ip"
  ssh "${ssh_opts[@]}" "opc@${ip}" bash -s <<REMOTE
set -euo pipefail
mkdir -p ~/.ssh
chmod 700 ~/.ssh
touch ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
grep -qF '${line}' ~/.ssh/authorized_keys 2>/dev/null || echo '${line}' >> ~/.ssh/authorized_keys
hostname
REMOTE
done

echo "==> verify with deploy key"
for ip in "${APPS[@]}"; do
  ssh -i "${HOME}/.ssh/id_ed25519_prod_deploy" -o BatchMode=yes -o StrictHostKeyChecking=accept-new \
    "opc@${ip}" hostname
done

echo "OK — remove bootstrap key: rm -f $BOOT"