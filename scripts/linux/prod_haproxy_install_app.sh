#!/usr/bin/env bash
# D4 — HAProxy :5000 on one prod app node (app-1 or app-2). Run ON THAT HOST as root:
#   sudo bash prod_haproxy_install_app.sh 10.50.2.157 10.50.2.246
#
# OL9: haproxy.service always loads /etc/haproxy/haproxy.cfg AND /etc/haproxy/conf.d.
# This script uses a systemd drop-in so only our Patroni cfg is loaded (prod-safe).
#
# SSOT: spec/plans/PROD_PHASE_D_STEP_BY_STEP.md D4
set -euo pipefail

DB1_IP="${1:-10.50.2.157}"
DB2_IP="${2:-10.50.2.246}"

log() { echo "[prod_haproxy_install_app] $*"; }

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run as root: sudo bash $0 ${DB1_IP} ${DB2_IP}" >&2
  exit 1
fi

dnf -y install haproxy policycoreutils-python-utils 2>/dev/null || dnf -y install haproxy

if [[ -f /etc/haproxy/haproxy.cfg ]]; then
  cp -a /etc/haproxy/haproxy.cfg "/etc/haproxy/haproxy.cfg.bak.$(date +%s)"
fi

install -d -m 0755 /etc/haproxy/conf.d
if compgen -G '/etc/haproxy/conf.d/*.cfg' >/dev/null; then
  bak="/etc/haproxy/conf.d.bak.$(date +%s)"
  install -d -m 0755 "$bak"
  mv /etc/haproxy/conf.d/*.cfg "$bak/"
  log "Parked stock conf.d snippets in ${bak}"
fi

cat >/etc/haproxy/haproxy.cfg <<EOF
# mana-guruji-prod — Patroni primary via :5000 (managed; see repo deploy/production/haproxy.cfg.example)
global
    maxconn     4000
    user        haproxy
    group       haproxy

defaults
    mode                    tcp
    timeout connect         5s
    timeout client          60s
    timeout server          60s

frontend pg_front
    bind *:5000
    default_backend pg_patroni

backend pg_patroni
    option httpchk GET /master
    http-check expect status 200
    default-server inter 3s fall 3 rise 2 on-marked-down shutdown-sessions
    server db1 ${DB1_IP}:5432 check port 8008
    server db2 ${DB2_IP}:5432 check port 8008
EOF

install -d -m 0755 /etc/systemd/system/haproxy.service.d
cat >/etc/systemd/system/haproxy.service.d/10-mana-guruji.conf <<'DROPIN'
# Single config file — do not merge surprise fragments from conf.d (OL9 default unit).
[Service]
Type=simple
TimeoutStartSec=60
ExecStartPre=
ExecStart=
ExecReload=
# Single-process foreground (no -Ws): stock unit uses Type=notify + master-worker; that combo
# failed to become "active" here even when manual -Ws loaded OK (db-2 /master 503 is normal).
ExecStartPre=/usr/sbin/haproxy -f /etc/haproxy/haproxy.cfg -c
ExecStart=/usr/sbin/haproxy -f /etc/haproxy/haproxy.cfg
ExecReload=/bin/kill -USR2 $MAINPID
DROPIN

# OL9: port 5000 is usually commplex_main_port_t (haproxy_t may bind it).
# Patroni checks need TCP to db:8008 / :5432 — use official boolean (not haproxy_port_t in semanage).
if [[ "$(getenforce 2>/dev/null)" == "Enforcing" ]]; then
  setsebool -P haproxy_connect_any 1
fi

chown root:root /etc/haproxy/haproxy.cfg
chmod 644 /etc/haproxy/haproxy.cfg
if command -v restorecon >/dev/null; then
  restorecon -v /etc/haproxy/haproxy.cfg /etc/haproxy/conf.d 2>/dev/null || restorecon -Rv /etc/haproxy
fi

if systemctl is-active firewalld &>/dev/null; then
  firewall-cmd --permanent --add-port=5000/tcp
  firewall-cmd --reload
fi

haproxy -f /etc/haproxy/haproxy.cfg -c
systemctl daemon-reload
systemctl enable haproxy
systemctl reset-failed haproxy 2>/dev/null || true
systemctl restart haproxy
systemctl is-active haproxy
ss -lntp | grep ':5000' || { log "ERROR: :5000 not listening"; exit 1; }
log "OK — HAProxy :5000 on $(hostname -s)"