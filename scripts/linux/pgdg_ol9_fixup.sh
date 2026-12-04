#!/usr/bin/env bash
# PGDG yum repos on Oracle Linux 9 aarch64: default .repo files break dnf (404 on pgdg-common/pgdg18).
set -euo pipefail

PGDG_OL9_REPOS=(pgdg16-ol9-aarch64 pgdg-common-ol9-aarch64 pgdg-extras-ol9-aarch64)

PGDG_GPG_URLS=(
  "https://download.postgresql.org/pub/repos/yum/keys/RPM-GPG-KEY-PGDG"
  "https://download.postgresql.org/pub/repos/yum/keys/PGDG-RPM-GPG-KEY-RHEL"
  "https://www.postgresql.org/media/keys/ACCC4CF8.asc"
)

# bootstrap_python_runtime runs as opc — repo files and rpm --import need elevated privs.
pgdg_sudo() {
  if [[ "$(id -u)" -eq 0 ]]; then
    "$@"
  else
    sudo "$@"
  fi
}

pgdg_import_all_keys() {
  local tmp url f
  tmp="$(mktemp /var/tmp/pgdg-gpg.XXXXXX)"
  for url in "${PGDG_GPG_URLS[@]}"; do
    if curl -fsSL "$url" -o "$tmp"; then
      pgdg_sudo rpm --import "$tmp" 2>/dev/null || true
    fi
  done
  for f in /etc/pki/rpm-gpg/PGDG* /etc/pki/rpm-gpg/RPM-GPG-KEY-PGDG*; do
    [[ -f "$f" ]] && pgdg_sudo rpm --import "$f" 2>/dev/null || true
  done
  rm -f "$tmp"
}

pgdg_gpgkey_repo_line() {
  local -a keys=()
  local f
  for f in /etc/pki/rpm-gpg/PGDG* /etc/pki/rpm-gpg/RPM-GPG-KEY-PGDG*; do
    [[ -f "$f" ]] && keys+=("file://${f}")
  done
  keys+=("${PGDG_GPG_URLS[@]}")
  local IFS=' '
  echo "${keys[*]}"
}

pgdg_ensure_reporpms() {
  local arch
  arch="$(uname -m)"
  if ! rpm -q pgdg-redhat-repo &>/dev/null; then
    pgdg_sudo dnf install -y "https://download.postgresql.org/pub/repos/yum/reporpms/EL-9-${arch}/pgdg-redhat-repo-latest.noarch.rpm"
  fi
  pgdg_import_all_keys
}

pgdg_fixup_ol9_aarch64() {
  [[ "$(uname -m)" == "aarch64" ]] || return 0
  [[ -f /etc/oracle-release ]] || grep -qi 'oracle linux' /etc/os-release 2>/dev/null || return 0

  pgdg_ensure_reporpms

  local gpg_line
  gpg_line="$(pgdg_gpgkey_repo_line)"

  pgdg_sudo rm -f /etc/yum.repos.d/pgdg-redhat-all.repo /etc/yum.repos.d/pgdg-redhat.repo
  pgdg_sudo rm -f /etc/yum.repos.d/pgdg16-ol9-aarch64.repo
  if ls /etc/yum.repos.d/pgdg*.repo >/dev/null 2>&1; then
    while IFS= read -r repo; do
      [[ -n "$repo" ]] && pgdg_sudo dnf -qy config-manager --disable "$repo" 2>/dev/null || true
    done < <(grep -hoP '^\[\K[^\]]+' /etc/yum.repos.d/pgdg*.repo 2>/dev/null | sort -u)
  fi

  pgdg_sudo tee /etc/yum.repos.d/pgdg-ol9-aarch64-pinned.repo >/dev/null <<EOF
[pgdg16-ol9-aarch64]
name=PostgreSQL 16 OL9 aarch64 (PGDG)
baseurl=https://download.postgresql.org/pub/repos/yum/16/redhat/rhel-9-aarch64
enabled=1
gpgcheck=1
gpgkey=${gpg_line}

[pgdg-common-ol9-aarch64]
name=PostgreSQL common OL9 aarch64 (PGDG)
baseurl=https://download.postgresql.org/pub/repos/yum/common/redhat/rhel-9-aarch64
enabled=1
gpgcheck=1
gpgkey=${gpg_line}

[pgdg-extras-ol9-aarch64]
name=PostgreSQL extras OL9 aarch64 (PGDG) — GDAL/GEOS/PROJ for PostGIS
baseurl=https://download.postgresql.org/pub/repos/yum/extras/redhat/rhel-9-aarch64
enabled=1
gpgcheck=1
gpgkey=${gpg_line}
EOF

  pgdg_import_all_keys
  pgdg_sudo dnf clean metadata -y 2>/dev/null || true
}

pgdg_allow_insecure_repos() {
  # D3 bootstrap only: packages still from official PGDG baseurl over HTTPS.
  if [[ -f /etc/yum.repos.d/pgdg-ol9-aarch64-pinned.repo ]]; then
    pgdg_sudo sed -i 's/^gpgcheck=1$/gpgcheck=0/' /etc/yum.repos.d/pgdg-ol9-aarch64-pinned.repo
    pgdg_sudo dnf clean packages -y 2>/dev/null || true
  fi
}

pgdg_enable_flags() {
  local flags=""
  for r in "${PGDG_OL9_REPOS[@]}"; do
    flags+=" --enablerepo=${r}"
  done
  printf '%s' "$flags"
}

pgdg_disable_for_dnf_extras() {
  echo "--disablerepo=pgdg* --disablerepo=pgdg16-ol9-aarch64 --disablerepo=pgdg-common-ol9-aarch64 --disablerepo=pgdg-extras-ol9-aarch64"
}

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
  pgdg_fixup_ol9_aarch64
  echo "pgdg_ol9_fixup: OK"
fi