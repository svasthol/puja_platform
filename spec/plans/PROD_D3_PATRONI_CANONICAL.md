# Phase D3 — Patroni + PostgreSQL 16 (canonical)

**Prereq:** **D2 Done** — etcd 3/3 on app-1, app-2, cache-1  
**Hosts:** **db-1** `10.50.2.157`, **db-2** `10.50.2.246`  
**Orchestrator:** **cache-1** (same pattern as D2)

---

## Before you run

| # | Check |
|---|--------|
| 1 | `etcdctl endpoint health` 3/3 from cache-1 |
| 2 | **D1:** `df -h /var/lib/postgresql` ~100G on both db nodes |
| 3 | **SSH:** cache → db uses **`~/.ssh/id_laptop_bootstrap`** (laptop `id_ed25519`), **not** the app deploy key — see below |
| 4 | Copy scripts to cache-1 (until on `origin/dev`): `prod_patroni_install_db.sh`, `prod_patroni_bootstrap_from_cache1.sh`, `pgdg_ol9_fixup.sh` |
| 5 | `sed -i 's/\r$//'` after SCP from Windows |

---

## One-time: cache-1 → db SSH (fix `Permission denied`)

db-1/db-2 only trust keys from **Terraform launch** (your laptop pubkey). The **deploy** key on cache works for **apps only**.

**On Windows** (Bastion SCP to cache-1):

```powershell
. .\infra\oci\scripts\prod-bastion.config.ps1
$bastionUser = "${ProdBastionSessionOcid}@${ProdBastionHost}"
$proxyInner  = "ssh -i `"$ProdSshPrivateKey`" -W %h:%p -p 22 $bastionUser"
scp @("-i", $ProdSshPrivateKey, "-o", "ProxyCommand=$proxyInner") `
  $env:USERPROFILE\.ssh\id_ed25519 `
  opc@10.50.2.144:.ssh/id_laptop_bootstrap
```

**On cache-1:**

```bash
chmod 600 ~/.ssh/id_laptop_bootstrap
ssh -i ~/.ssh/id_laptop_bootstrap -o BatchMode=yes opc@10.50.2.157 hostname
ssh -i ~/.ssh/id_laptop_bootstrap -o BatchMode=yes opc@10.50.2.246 hostname
```

Remove after Phase D: `rm -f ~/.ssh/id_laptop_bootstrap`

---

## GPG fix on db-1 (if bootstrap failed GPG check)

**Production fix:** import **`PGDG-RPM-GPG-KEY-RHEL`** (+ ACCC4CF8 + RPM-GPG-KEY-PGDG) and repin repos — script `prod_pgdg_gpg_fix_on_host.sh` (needs `pgdg_ol9_fixup.sh` in same directory).

From **cache-1**:

```bash
cd /opt/mana-guruji/src/puja_platform/scripts/linux
scp -i ~/.ssh/id_laptop_bootstrap pgdg_ol9_fixup.sh prod_pgdg_gpg_fix_on_host.sh opc@10.50.2.157:/tmp/
ssh -i ~/.ssh/id_laptop_bootstrap opc@10.50.2.157 \
  'sed -i "s/\r$//" /tmp/*.sh && cd /tmp && sudo bash prod_pgdg_gpg_fix_on_host.sh'
```

Repeat on **db-2** (`10.50.2.246`) if needed. Then re-run `prod_patroni_bootstrap_from_cache1.sh`.

If the script ends with `gpgcheck=0 on PGDG pins`, that is **acceptable for D3 bootstrap** (packages still from `download.postgresql.org` over HTTPS); log incident **#18**.

---

## One command (cache-1)

```bash
cd /opt/mana-guruji/src/puja_platform
chmod +x scripts/linux/prod_patroni_bootstrap_from_cache1.sh
./scripts/linux/prod_patroni_bootstrap_from_cache1.sh
```

**Success:** `OK — D3 Patroni cluster has a leader` and `patronictl list` shows **one Leader, one Replica**.

---

## Acceptance

```bash
# DCS must be etcd3 (D2 is etcd 3.5 — no /v2 API)
ssh opc@10.50.2.157 'sudo -u postgres /usr/local/bin/patronictl -c /etc/patroni/patroni.yml list'
ssh opc@10.50.2.157 'sudo -u postgres /usr/pgsql-16/bin/psql -tc "SELECT version();"'
```

**Secrets:** `/etc/patroni/secrets.env` on **both** db nodes (superuser + replication) — store in **Vault** before Phase E.

**Not in D3:** `CREATE EXTENSION`, `bootstrap.sh`, pgBackRest archive (Phase E / punch list).

---

## Clean retry

On **each** db node:

```bash
sudo systemctl stop patroni
sudo rm -rf /var/lib/postgresql/16/data
sudo rm -f /etc/patroni/secrets.env   # only if regenerating passwords
```

Re-run bootstrap from cache-1.

---

## Tracker sync (when D3 passes)

1. [`PROD_IMPLEMENTATION_TRACKER.md`](./PROD_IMPLEMENTATION_TRACKER.md) — D3 Done  
2. [`PROD_BUILD_INCIDENTS.md`](./PROD_BUILD_INCIDENTS.md) — any surprises  
3. PM CSV **PRD-D3-001** Completed  
4. [`OCI_PROD_APPLY_SHEET.md`](./OCI_PROD_APPLY_SHEET.md) §1.1 partial note