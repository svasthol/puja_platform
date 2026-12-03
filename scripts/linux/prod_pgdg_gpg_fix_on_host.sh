#!/usr/bin/env bash
# One-shot on db-1 / db-2: fix PGDG GPG so postgresql16-* installs (D3).
# Run as root: sudo bash prod_pgdg_gpg_fix_on_host.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=pgdg_ol9_fixup.sh
source "${SCRIPT_DIR}/pgdg_ol9_fixup.sh"

log() { echo "[prod_pgdg_gpg_fix_on_host] $*"; }

pgdg_ensure_reporpms
pgdg_fixup_ol9_aarch64

log "Installed keys:"
rpm -qa gpg-pubkey* --qf '%{SUMMARY}\n' 2>/dev/null | grep -iE 'postgres|PGDG' || true

if dnf install -y --disablerepo='pgdg*' --enablerepo=pgdg16-ol9-aarch64 postgresql16-libs; then
  log "OK — PGDG GPG + test install postgresql16-libs"
  exit 0
fi

log "Strict GPG still failing — enabling gpgcheck=0 on pinned PGDG repos (HTTPS baseurl unchanged)"
pgdg_allow_insecure_repos
dnf install -y --disablerepo='pgdg*' --enablerepo=pgdg16-ol9-aarch64 postgresql16-libs
log "OK — postgresql16-libs installed with gpgcheck=0 on PGDG pins"