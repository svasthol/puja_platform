#!/usr/bin/env bash
# D2 (canonical) — install 3-node etcd from **cache-1** only (P0-CI orchestrator).
# Prereq: G2 deploy SSH cache → app-1/app-2 (~/.ssh/config + id_ed25519_prod_deploy).
#
# Usage (on cache-1 as opc):
#   cd /opt/mana-guruji/src/puja_platform
#   chmod +x scripts/linux/prod_etcd_bootstrap_from_cache1.sh
#   ./scripts/linux/prod_etcd_bootstrap_from_cache1.sh
#
# SSOT: spec/plans/OCI_ETCD_PATRONI.md · PROD_PHASE_D_STEP_BY_STEP.md
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MEMBER="${SCRIPT_DIR}/prod_etcd_install_member.sh"
SSH_OPTS=(-o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20)

MEMBERS=(
  "app-1:10.50.1.167"
  "app-2:10.50.1.207"
  "cache-1:10.50.2.144"
)

BOOTSTRAP_ID="prod-etcd-defer-start-v2"

log() { echo "[prod_etcd_bootstrap_from_cache1] $*"; }

log "Using ${BOOTSTRAP_ID} (config all nodes, then start etcd together)"

if [[ ! -f "$MEMBER" ]]; then
  log "ERROR: missing $MEMBER"
  exit 1
fi

check_ssh() {
  local host=$1
  log "SSH check $host"
  ssh "${SSH_OPTS[@]}" "opc@${host}" hostname
}

probe_peer_ports() {
  local from_ip=$1
  log "Peer port probe from ${from_ip} (2380 must not be 'no route to host')"
  ssh "${SSH_OPTS[@]}" "opc@${from_ip}" bash -s <<'PROBE'
set -euo pipefail
fail=0
for peer in 10.50.1.167 10.50.1.207 10.50.2.144; do
  if timeout 2 bash -c "echo >/dev/tcp/${peer}/2380" 2>/dev/null; then
  echo "  OK  ${peer}:2380"
  else
  echo "  FAIL ${peer}:2380 — fix firewalld and OCI NSG (ETCD-A-A, ETCD-P-D)"
  fail=1
  fi
done
exit "$fail"
PROBE
}

install_remote() {
  local name=$1 ip=$2
  log "Installing etcd member ${name} @ ${ip}"
  scp -q "${SSH_OPTS[@]}" "$MEMBER" "opc@${ip}:/tmp/prod_etcd_install_member.sh"
  ssh "${SSH_OPTS[@]}" "opc@${ip}" \
    "sed -i 's/\r$//' /tmp/prod_etcd_install_member.sh && sudo env PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin ETCD_DEFER_START=1 bash /tmp/prod_etcd_install_member.sh ${name} ${ip}"
}

start_etcd_local() {
  log "Starting etcd on cache-1"
  sudo systemctl start etcd
}

start_etcd_remote() {
  local ip=$1
  log "Starting etcd on ${ip}"
  ssh "${SSH_OPTS[@]}" "opc@${ip}" "sudo systemctl start etcd"
}

check_ssh 10.50.1.167
check_ssh 10.50.1.207

if ! probe_peer_ports 10.50.1.167; then
  log "WARNING: connectivity failed — fix firewalld/NSG then re-run (see PROD_D2_ETCD_CANONICAL.md)"
fi

install_remote app-1 10.50.1.167
install_remote app-2 10.50.1.207

log "Installing etcd member cache-1 @ 10.50.2.144 (local)"
sudo env ETCD_DEFER_START=1 bash "$MEMBER" cache-1 10.50.2.144

log "Starting all etcd members (parallel cluster boot)"
start_etcd_remote 10.50.1.167
start_etcd_remote 10.50.1.207
start_etcd_local

sleep 5

log "Cluster health check"
ETCDCTL_BIN="/usr/local/bin/etcdctl"
if [[ ! -x "$ETCDCTL_BIN" ]]; then
  ETCDCTL_BIN="$(command -v etcdctl)"
fi
export ETCDCTL_API=3
export ETCDCTL_ENDPOINTS="http://10.50.1.167:2379,http://10.50.1.207:2379,http://10.50.2.144:2379"
if "$ETCDCTL_BIN" endpoint health; then
  log "OK — D2 etcd complete (3/3)"
else
  log "FAIL — paste journalctl -u etcd from failing host into PROD_BUILD_INCIDENTS"
  exit 1
fi