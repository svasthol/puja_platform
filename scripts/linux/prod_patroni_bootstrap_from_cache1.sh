#!/usr/bin/env bash
# D3 (canonical) — Patroni + PG16 on db-1/db-2 from cache-1 only.
# Prereq: D2 etcd 3/3; SSH cache → db (~/.ssh/id_laptop_bootstrap or ssh config).
#
# Usage (cache-1):
#   cd /opt/mana-guruji/src/puja_platform
#   ./scripts/linux/prod_patroni_bootstrap_from_cache1.sh
#
set -euo pipefail

BOOTSTRAP_ID="prod-patroni-defer-start-v1"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DB="${SCRIPT_DIR}/prod_patroni_install_db.sh"
PGDG_FIXUP="${SCRIPT_DIR}/pgdg_ol9_fixup.sh"
SSH_OPTS=(-o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=25)
DB_BOOT_KEY="${HOME}/.ssh/id_laptop_bootstrap"

DB1_IP="10.50.2.157"
DB2_IP="10.50.2.246"
ETCDCTL_BIN="/usr/local/bin/etcdctl"

log() { echo "[prod_patroni_bootstrap_from_cache1] $*"; }

log "Using ${BOOTSTRAP_ID}"

if [[ ! -f "$DB_BOOT_KEY" ]]; then
  log "ERROR: missing ${DB_BOOT_KEY}"
  log "Copy laptop private key once (same key as Bastion/Connect-ProdFleet):"
  log "  Windows: scp id_ed25519 to opc@cache-1:~/.ssh/id_laptop_bootstrap"
  log "  cache:   chmod 600 ~/.ssh/id_laptop_bootstrap"
  log "See PROD_G2_STEP_BY_STEP.md (Phase D db hop)."
  exit 1
fi
chmod 600 "$DB_BOOT_KEY"
SSH_OPTS+=(-i "$DB_BOOT_KEY")

for f in "$INSTALL_DB" "$PGDG_FIXUP"; do
  if [[ ! -f "$f" ]]; then
    log "ERROR: missing $f"
    exit 1
  fi
done

check_ssh() {
  local ip=$1
  log "SSH check ${ip}"
  ssh "${SSH_OPTS[@]}" "opc@${ip}" hostname
}

check_etcd() {
  if [[ ! -x "$ETCDCTL_BIN" ]]; then
    ETCDCTL_BIN="$(command -v etcdctl || true)"
  fi
  export ETCDCTL_API=3
  export ETCDCTL_ENDPOINTS="http://10.50.1.167:2379,http://10.50.1.207:2379,http://10.50.2.144:2379"
  log "etcd precondition"
  if ! "$ETCDCTL_BIN" endpoint health; then
    log "ERROR: etcd not healthy — finish D2 first"
    exit 1
  fi
}

install_remote() {
  local name=$1 ip=$2
  log "Installing Patroni stack ${name} @ ${ip}"
  scp -q "${SSH_OPTS[@]}" "$INSTALL_DB" "$PGDG_FIXUP" "opc@${ip}:/tmp/"
  ssh "${SSH_OPTS[@]}" "opc@${ip}" bash -s <<REMOTE
set -euo pipefail
sed -i 's/\r$//' /tmp/prod_patroni_install_db.sh /tmp/pgdg_ol9_fixup.sh
sudo install -m 0755 /tmp/prod_patroni_install_db.sh /usr/local/sbin/prod_patroni_install_db.sh
sudo install -m 0755 /tmp/pgdg_ol9_fixup.sh /usr/local/sbin/pgdg_ol9_fixup.sh
cd /usr/local/sbin
sudo env PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin PATRONI_DEFER_START=1 bash ./prod_patroni_install_db.sh ${name} ${ip}
REMOTE
}

start_remote() {
  local ip=$1
  log "Starting patroni on ${ip}"
  ssh "${SSH_OPTS[@]}" "opc@${ip}" "sudo systemctl start patroni"
}

wait_cluster() {
  local n=0
  while (( n < 30 )); do
    if ssh "${SSH_OPTS[@]}" "opc@${DB1_IP}" "sudo /usr/local/bin/patronictl -c /etc/patroni/patroni.yml list" 2>/dev/null | grep -q Leader; then
      return 0
    fi
    sleep 5
    n=$((n + 1))
  done
  return 1
}

check_etcd
check_ssh "$DB1_IP"
check_ssh "$DB2_IP"

install_remote db-1 "$DB1_IP"

log "Sync db-1 secrets → db-2 (single replicator/superuser password on cluster)"
scp -q "${SSH_OPTS[@]}" "opc@${DB1_IP}:/etc/patroni/secrets.env" /tmp/patroni-secrets.env 2>/dev/null || {
  ssh "${SSH_OPTS[@]}" "opc@${DB1_IP}" "sudo cat /etc/patroni/secrets.env" >/tmp/patroni-secrets.env
}
chmod 600 /tmp/patroni-secrets.env
scp -q "${SSH_OPTS[@]}" /tmp/patroni-secrets.env "opc@${DB2_IP}:/tmp/patroni-secrets.env"
rm -f /tmp/patroni-secrets.env

install_remote_with_secrets() {
  local name=$1 ip=$2
  log "Installing Patroni stack ${name} @ ${ip} (shared secrets)"
  scp -q "${SSH_OPTS[@]}" "$INSTALL_DB" "$PGDG_FIXUP" "opc@${ip}:/tmp/"
  ssh "${SSH_OPTS[@]}" "opc@${ip}" bash -s <<REMOTE
set -euo pipefail
sed -i 's/\r$//' /tmp/prod_patroni_install_db.sh /tmp/pgdg_ol9_fixup.sh
sudo install -m 0755 /tmp/prod_patroni_install_db.sh /usr/local/sbin/prod_patroni_install_db.sh
sudo install -m 0755 /tmp/pgdg_ol9_fixup.sh /usr/local/sbin/pgdg_ol9_fixup.sh
cd /usr/local/sbin
sudo env PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
  PATRONI_DEFER_START=1 PATRONI_SECRETS_FILE=/tmp/patroni-secrets.env \
  bash ./prod_patroni_install_db.sh ${name} ${ip}
REMOTE
}

install_remote_with_secrets db-2 "$DB2_IP"

log "Starting Patroni (db-1 first, then db-2)"
start_remote "$DB1_IP"
sleep 15
start_remote "$DB2_IP"
sleep 10

log "Cluster status"
if wait_cluster; then
  ssh "${SSH_OPTS[@]}" "opc@${DB1_IP}" "sudo /usr/local/bin/patronictl -c /etc/patroni/patroni.yml list"
  log "OK — D3 Patroni cluster has a leader"
else
  log "FAIL — no Leader yet; ssh db-1: sudo journalctl -u patroni -n 80"
  exit 1
fi