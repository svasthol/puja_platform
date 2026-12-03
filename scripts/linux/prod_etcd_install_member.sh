#!/usr/bin/env bash
# D2 — install one member of prod etcd (app-1, app-2, cache-1).
# Run on THAT host only:
#   sudo bash prod_etcd_install_member.sh app-1 10.50.1.167
#   sudo bash prod_etcd_install_member.sh app-2 10.50.1.207
#   sudo bash prod_etcd_install_member.sh cache-1 10.50.2.144
#
# After all three started: ETCDCTL_API=3 etcdctl endpoint health --cluster
# SSOT: spec/plans/OCI_ETCD_PATRONI.md
# OL9 aarch64 has no etcd RPM — installs pinned GitHub release when dnf misses.
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "Usage: sudo $0 <etcd-name> <this-node-ip>" >&2
  echo "  app-1   10.50.1.167" >&2
  echo "  app-2   10.50.1.207" >&2
  echo "  cache-1 10.50.2.144" >&2
  exit 1
fi

ETCD_NAME="$1"
NODE_IP="$2"
CLUSTER='app-1=http://10.50.1.167:2380,app-2=http://10.50.1.207:2380,cache-1=http://10.50.2.144:2380'
TOKEN='mana-guruji-prod-etcd'
ETCD_VERSION="${ETCD_VERSION:-3.5.16}"
ETCD_BIN="/usr/local/bin/etcd"
ETCDCTL_BIN="/usr/local/bin/etcdctl"

log() { echo "[prod_etcd_install_member] $*"; }

systemctl stop etcd 2>/dev/null || true
systemctl reset-failed etcd 2>/dev/null || true

if [[ "${NODE_IP}" != "10.50.1.167" && "${NODE_IP}" != "10.50.1.207" && "${NODE_IP}" != "10.50.2.144" ]]; then
  log "WARN: unexpected IP ${NODE_IP} — confirm fleet inventory"
fi

etcd_arch() {
  case "$(uname -m)" in
    aarch64 | arm64) echo arm64 ;;
    x86_64 | amd64)  echo amd64 ;;
    *)
      log "ERROR: unsupported CPU arch $(uname -m)"
      exit 1
      ;;
  esac
}

ensure_etcd_user() {
  if ! id etcd &>/dev/null; then
    useradd -r -s /sbin/nologin -d /var/lib/etcd -c "etcd DCS" etcd
  fi
}

link_etcd_bins() {
  ln -sf "$ETCD_BIN" /usr/bin/etcd
  ln -sf "$ETCDCTL_BIN" /usr/bin/etcdctl
}

print_etcd_version() {
  if [[ -x "$ETCD_BIN" ]]; then
    "$ETCD_BIN" --version | head -1
  elif command -v etcd &>/dev/null; then
    etcd --version | head -1
  else
    log "ERROR: etcd binary missing after install"
    exit 1
  fi
}

install_etcd_from_binary() {
  local arch dir tgz url
  arch="$(etcd_arch)"
  tgz="etcd-v${ETCD_VERSION}-linux-${arch}.tar.gz"
  url="https://github.com/etcd-io/etcd/releases/download/v${ETCD_VERSION}/${tgz}"
  dir="/tmp/etcd-v${ETCD_VERSION}-linux-${arch}"

  log "Installing etcd v${ETCD_VERSION} (${arch}) from ${url}"
  curl -fsSL "$url" -o "/tmp/${tgz}"
  rm -rf "$dir"
  tar -xzf "/tmp/${tgz}" -C /tmp
  install -m 0755 "${dir}/etcd" "$ETCD_BIN"
  install -m 0755 "${dir}/etcdctl" "$ETCDCTL_BIN"
  link_etcd_bins
  print_etcd_version
}

open_host_firewall_etcd() {
  if systemctl is-active firewalld &>/dev/null; then
    log "Opening firewalld :2379/:2380 (OL9 default blocks raft peers)"
    firewall-cmd --permanent --add-port=2379/tcp
    firewall-cmd --permanent --add-port=2380/tcp
    firewall-cmd --reload
  else
    log "firewalld inactive — host firewall not blocking etcd"
  fi
}

install_etcd_systemd_unit() {
  ensure_etcd_user
  tee /etc/systemd/system/etcd.service >/dev/null <<EOF
[Unit]
Description=etcd key-value store (Patroni DCS)
Documentation=https://etcd.io/docs/
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=etcd
EnvironmentFile=-/etc/etcd/etcd.conf
ExecStart=${ETCD_BIN}
Restart=on-failure
RestartSec=5s
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
EOF
  log "Installed /etc/systemd/system/etcd.service (binary)"
}

ensure_etcd_installed() {
  if [[ -x "$ETCD_BIN" ]]; then
    link_etcd_bins
    print_etcd_version
    return 0
  fi
  if command -v etcd &>/dev/null; then
    print_etcd_version
    return 0
  fi

  if dnf -y -q install etcd &>/dev/null; then
    log "Installed etcd from distro RPM"
    print_etcd_version
    return 0
  fi

  log "No etcd RPM on this host (common on OL9 aarch64)"
  install_etcd_from_binary
  install_etcd_systemd_unit
}

ensure_etcd_installed

mkdir -p /var/lib/etcd /etc/etcd
ensure_etcd_user
chown -R etcd:etcd /var/lib/etcd
chmod 700 /var/lib/etcd

tee /etc/etcd/etcd.conf >/dev/null <<EOF
# Managed by prod_etcd_install_member.sh — Patroni DCS
ETCD_NAME=${ETCD_NAME}
ETCD_DATA_DIR=/var/lib/etcd
ETCD_LISTEN_PEER_URLS=http://${NODE_IP}:2380
ETCD_LISTEN_CLIENT_URLS=http://127.0.0.1:2379,http://${NODE_IP}:2379
ETCD_INITIAL_ADVERTISE_PEER_URLS=http://${NODE_IP}:2380
ETCD_ADVERTISE_CLIENT_URLS=http://${NODE_IP}:2379
ETCD_INITIAL_CLUSTER=${CLUSTER}
ETCD_INITIAL_CLUSTER_STATE=new
ETCD_INITIAL_CLUSTER_TOKEN=${TOKEN}
EOF

if [[ -x "$ETCD_BIN" ]] && [[ ! -f /etc/systemd/system/etcd.service ]]; then
  install_etcd_systemd_unit
elif [[ ! -f /etc/systemd/system/etcd.service ]] && ! systemctl cat etcd.service 2>/dev/null | grep -q 'EnvironmentFile.*etcd.conf'; then
  install_etcd_systemd_unit
elif [[ -f /etc/systemd/system/etcd.service ]]; then
  if grep -q '^Type=notify' /etc/systemd/system/etcd.service 2>/dev/null; then
    install_etcd_systemd_unit
  fi
fi

open_host_firewall_etcd

systemctl daemon-reload
systemctl enable etcd

if [[ "${ETCD_DEFER_START:-0}" == "1" ]]; then
  systemctl stop etcd 2>/dev/null || true
  log "Config ready for ${ETCD_NAME} (etcd start deferred — bootstrap starts cluster)"
  exit 0
fi

if ! systemctl restart etcd; then
  log "ERROR: etcd start failed on single node — re-run via prod_etcd_bootstrap_from_cache1.sh (defer-start)"
  exit 1
fi
systemctl status etcd --no-pager -l | head -20

log "Done ${ETCD_NAME}. After ALL members: ${ETCDCTL_BIN} endpoint health --cluster"