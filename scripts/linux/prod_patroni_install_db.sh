#!/usr/bin/env bash
# D3 — PostgreSQL 16 + PostGIS + Patroni on one prod db node (db-1 / db-2).
# Run on THAT host (as root via sudo):
#   sudo bash prod_patroni_install_db.sh db-1 10.50.2.157
#   sudo bash prod_patroni_install_db.sh db-2 10.50.2.246
#
# SSOT: spec/plans/PROD_D3_PATRONI_CANONICAL.md
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "Usage: sudo $0 <patroni-name> <this-node-ip>" >&2
  echo "  db-1  10.50.2.157" >&2
  echo "  db-2  10.50.2.246" >&2
  exit 1
fi

PATRONI_NAME="$1"
NODE_IP="$2"
SCOPE="${PATRONI_SCOPE:-mana-guruji-prod}"
DATA_DIR="${PATRONI_DATA_DIR:-/var/lib/postgresql/16/data}"
BIN_DIR="/usr/pgsql-16/bin"
PATRONI_BIN="/usr/local/bin/patroni"
ETCD_HOSTS=(
  "10.50.1.167:2379"
  "10.50.1.207:2379"
  "10.50.2.144:2379"
)

log() { echo "[prod_patroni_install_db] $*"; }

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PGDG_FIXUP="${SCRIPT_DIR}/pgdg_ol9_fixup.sh"
if [[ ! -f "$PGDG_FIXUP" ]]; then
  PGDG_FIXUP="$(dirname "$SCRIPT_DIR")/pgdg_ol9_fixup.sh"
fi

if [[ ! -f "$PGDG_FIXUP" ]]; then
  log "ERROR: missing pgdg_ol9_fixup.sh next to this script"
  exit 1
fi

# shellcheck source=pgdg_ol9_fixup.sh
source "$PGDG_FIXUP"

open_db_firewall() {
  if systemctl is-active firewalld &>/dev/null; then
    log "Opening firewalld :5432 / :8008"
    firewall-cmd --permanent --add-port=5432/tcp
    firewall-cmd --permanent --add-port=8008/tcp
    firewall-cmd --reload
  fi
}

pgdg_dnf_install_pg16() {
  local pgdg_enable
  pgdg_enable="$(pgdg_enable_flags)"
  dnf install -y --disablerepo='pgdg*' ${pgdg_enable} \
    postgresql16-server postgresql16-contrib postgresql16-devel
}

install_pg_packages() {
  pgdg_fixup_ol9_aarch64
  local pgdg_enable
  pgdg_enable="$(pgdg_enable_flags)"
  dnf -qy module disable postgresql || true
  dnf install -y oraclelinux-developer-release-el9 2>/dev/null || true
  dnf config-manager --enable ol9_codeready_builder 2>/dev/null || true
  dnf install -y oracle-epel-release-el9 2>/dev/null || true
  if ! pgdg_dnf_install_pg16; then
    log "WARN: PG16 install failed GPG — import PGDG-RPM-GPG-KEY-RHEL + retry"
    pgdg_import_all_keys
    pgdg_fixup_ol9_aarch64
    if ! pgdg_dnf_install_pg16; then
      log "WARN: D3 bootstrap — gpgcheck=0 on pinned PGDG only (HTTPS baseurl unchanged)"
      pgdg_allow_insecure_repos
      pgdg_dnf_install_pg16
    fi
  fi
  dnf install -y hdf5 xerces-c 2>/dev/null \
    || dnf install -y hdf5-aarch64 libxerces-c 2>/dev/null \
    || true
  dnf install -y --disablerepo='pgdg*' ${pgdg_enable} postgis34_16
  systemctl disable --now postgresql-16 2>/dev/null || true
}

install_patroni_pip() {
  if [[ ! -x "$PATRONI_BIN" ]]; then
    dnf install -y python3-pip python3-devel gcc libffi-devel openssl-devel
    python3 -m pip install --upgrade pip
  else
    log "Patroni already installed — ensuring etcd3 DCS deps"
    "$PATRONI_BIN" --version
  fi
  # etcd 3.5+ has no v2 API; patroni[etcd] talks /v2 and gets 404 (see PROD_BUILD_INCIDENTS).
  python3 -m pip install --break-system-packages 'patroni[etcd3]==3.3.2' psycopg2-binary
  ln -sf "$(command -v patroni)" /usr/local/bin/patroni 2>/dev/null || true
  ln -sf "$(command -v patronictl)" /usr/local/bin/patronictl 2>/dev/null || true
  ln -sf /usr/local/bin/patronictl /usr/bin/patronictl 2>/dev/null || true
  "$PATRONI_BIN" --version
}

ensure_secrets() {
  # Directory must be traverseable by User=postgres in patroni.service (root:root 0700 blocks config read).
  install -d -m 0750 -o postgres -g postgres /etc/patroni
  if [[ -n "${PATRONI_SECRETS_FILE:-}" && -f "${PATRONI_SECRETS_FILE}" ]]; then
    install -m 640 -o root -g postgres "${PATRONI_SECRETS_FILE}" /etc/patroni/secrets.env
    log "Installed secrets from PATRONI_SECRETS_FILE (db-1 SSOT)"
    # shellcheck disable=SC1091
    source /etc/patroni/secrets.env
    return 0
  fi
  if [[ ! -f /etc/patroni/secrets.env ]]; then
    umask 077
    cat >/etc/patroni/secrets.env <<EOF
PATRONI_SUPERUSER_PASSWORD=$(openssl rand -base64 24)
PATRONI_REPLICATION_PASSWORD=$(openssl rand -base64 24)
EOF
    chmod 640 /etc/patroni/secrets.env
    chown root:postgres /etc/patroni/secrets.env
    log "Wrote /etc/patroni/secrets.env — copy to Vault after D3"
  fi
  # shellcheck disable=SC1091
  source /etc/patroni/secrets.env
}

write_patroni_yml() {
  local etcd_yaml=""
  local h
  for h in "${ETCD_HOSTS[@]}"; do
    etcd_yaml+="    - ${h}"$'\n'
  done
  umask 077
  cat >/etc/patroni/patroni.yml <<EOF
scope: ${SCOPE}
namespace: /service/
name: ${PATRONI_NAME}

restapi:
  listen: 0.0.0.0:8008
  connect_address: ${NODE_IP}:8008

etcd3:
  hosts:
${etcd_yaml}
bootstrap:
  dcs:
    ttl: 30
    loop_wait: 10
    retry_timeout: 10
    maximum_lag_on_failover: 1048576
    postgresql:
      use_pg_rewind: true
      use_slots: true
      parameters:
        wal_level: replica
        hot_standby: "on"
        max_wal_senders: 10
        max_replication_slots: 10
        wal_log_hints: "on"
  initdb:
    - encoding: UTF8
    - data-checksums
  pg_hba:
    - host replication replicator 10.50.2.0/24 scram-sha-256
    - host replication replicator 10.50.1.0/24 scram-sha-256
    - host all all 10.50.0.0/16 scram-sha-256
    - local all all peer

postgresql:
  listen: 0.0.0.0:5432
  connect_address: ${NODE_IP}:5432
  data_dir: ${DATA_DIR}
  bin_dir: ${BIN_DIR}
  authentication:
    replication:
      username: replicator
      password: ${PATRONI_REPLICATION_PASSWORD}
    superuser:
      username: postgres
      password: ${PATRONI_SUPERUSER_PASSWORD}
  parameters:
    unix_socket_directories: /var/run/postgresql

tags:
  nofailover: false
  noloadbalance: false
  clonefrom: false
  nosync: false
EOF
  chown postgres:postgres /etc/patroni/patroni.yml
  chmod 600 /etc/patroni/patroni.yml
}

install_systemd_unit() {
  cat >/etc/systemd/system/patroni.service <<EOF
[Unit]
Description=Patroni PostgreSQL (${SCOPE})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=postgres
Group=postgres
EnvironmentFile=-/etc/patroni/secrets.env
ExecStart=${PATRONI_BIN} /etc/patroni/patroni.yml
ExecReload=/bin/kill -s HUP \$MAINPID
KillMode=process
Restart=on-failure
RestartSec=5s
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
EOF
}

prepare_data_dir() {
  install -d -m 0700 -o postgres -g postgres "$(dirname "$DATA_DIR")"
  if [[ "${PATRONI_FORCE_CLEAN:-0}" == "1" ]]; then
    log "PATRONI_FORCE_CLEAN=1 — removing ${DATA_DIR}"
    systemctl stop patroni 2>/dev/null || true
    rm -rf "${DATA_DIR}"
  fi
}

systemctl stop patroni 2>/dev/null || true
systemctl reset-failed patroni 2>/dev/null || true

open_db_firewall
install_pg_packages
install_patroni_pip
ensure_secrets
prepare_data_dir
write_patroni_yml
install_systemd_unit

systemctl daemon-reload
systemctl enable patroni

if [[ "${PATRONI_DEFER_START:-0}" == "1" ]]; then
  log "Config ready for ${PATRONI_NAME} (patroni start deferred)"
  exit 0
fi

systemctl restart patroni
systemctl status patroni --no-pager -l | head -25
log "Done ${PATRONI_NAME}. Run patronictl list on a db node after all members start."