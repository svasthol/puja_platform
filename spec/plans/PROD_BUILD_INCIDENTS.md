# Production **build** incidents (IaC + first cut)

**Purpose:** Same discipline as [`STAGING_DEPLOY_INCIDENTS.md`](./STAGING_DEPLOY_INCIDENTS.md) — **one row per surprise** during prod compartment / Terraform / stack install / first deploy.  
**Rule:** Paste logs here when something looks wrong — even if OCI partially succeeded.

---

## Incident log (prod build)

| # | Date | Phase | Symptom | Root cause | Fix (repo / ops) | Evidence |
|---|------|-------|---------|------------|------------------|----------|
| 1 | 2026-11-30 | A | `terraform plan ... \| Tee-Object` → **Too many command line arguments** | PowerShell splits `-out=phase-a.tfplan` when combined with piping | Use `Invoke-ProdTerraform.ps1 -Action plan -PlanFile phase-a.tfplan` (quotes `-out=`) | `terraform-plan-phase-a.log` |
| 2 | 2026-11-30 | A | `Set-OciConfig` OK but apply ends with **NativeCommandError** / empty `terraform :` | Terraform progress on **stderr** + `$ErrorActionPreference Stop` + `2>&1 \| Tee-Object` treats stderr as error | Fixed `Invoke-ProdTerraform.ps1` — use exit code, not Stop on stderr | `logs/terraform-apply-20261130-131747.log` |
| 3 | 2026-11-30 | A | Console looked failed; **38/39** resources in state | Apply **interrupted** before `oci_objectstorage_object_lifecycle_policy.pg_backups` finished (incident #2) | **Ops:** `terraform plan` (expect **1 to add**) → `Invoke-ProdTerraform.ps1 -Action apply` with new plan **or** `terraform apply` for lifecycle only | `terraform state list` — no lifecycle resource |
| 4 | 2026-11-30 | 0 | Prod compartment missing at first | Not created before first plan | Created `mana-guruji-production` via OCI CLI | OCID in `OCI_INFRA_STATUS.md` |
| 5 | 2026-11-30 | A | Console: **Default Security List** ingress `0.0.0.0/0` → **TCP 22** | OCI auto-creates permissive default SL on VCN; Terraform **does not** manage it yet (enforcement = **NSGs** on fleet VNICs) | **Ops (now):** no VMs — no exposure. **Before Phase C:** keep `ssh_ingress_cidrs` tight in `terraform.tfvars`; optional follow-up: custom subnet security lists in `prod_fleet` module | OCI console screenshot; [`nsgs.tf`](../../infra/oci/terraform/modules/prod_fleet/nsgs.tf) `ssh_ingress_cidrs` |
| 6 | 2026-11-30 | A | Apply: **400 InsufficientServicePermissions** on `pg_backups` lifecycle | Missing **service** policy for `objectstorage-ap-hyderabad-1` to manage `object-family` in prod compartment | **Fixed:** `storage_iam.tf`; apply `phase-a-lifecycle` — lifecycle + policy in state | `logs/terraform-apply-20261130-135719.log` → fixed `233747` |
| 7 | 2026-12-01 | G2 | `plan` **7 destroy** / **5 instance replace** after `ssh_public_key` heredoc | OCI Terraform **replaces** instances when launch `metadata.ssh_authorized_keys` changes | **Do not apply** that plan. **`lifecycle ignore_changes` on `metadata`**; add deploy key on apps via Console or `prod_append_deploy_key_on_apps.sh` | `phase-g2-ssh-keys.tfplan` |
| 8 | 2026-12-01 | G2 | `Add-ProdFleetSshMetadata.ps1` → **400** `ssh_authorized_keys` cannot be updated | OCI **immutable** SSH metadata on running VMs | Console **Edit instance → Add SSH key** on app-1/app-2 | OCI CLI |
| 9 | 2026-12-02 | D2 | `dnf install etcd` → **No match for argument: etcd** on OL9 **aarch64** | etcd RPM not in Oracle Linux 9 appstream for ARM | **`prod_etcd_install_member.sh`** pins **v3.5.16** GitHub binary + systemd unit | app-1 install log |
| 10 | 2026-12-02 | D2 | `dial tcp …:2380: connect: no route to host`; `etcd.service` **timeout** | **firewalld** blocks raft ports; member 1 started before peers / `Type=notify` | Open **2379/2380**; bootstrap **defer-start-v2** + `Type=simple` | app-1 journalctl |
| 11 | 2026-12-02 | D2 | `env: 'bash\r': No such file or directory` | Windows **CRLF** on scripts copied via SCP | `sed -i 's/\r$//'`; ship **LF** from repo (`.gitattributes`) | cache-1 |
| 12 | 2026-12-02 | D2 | `git pull origin dev` — etcd scripts missing | Scripts only on laptop branch; **not** on `origin/dev` yet | SCP from laptop until PR merges etcd scripts | cache-1 clone |
| 13 | 2026-12-02 | D2 | `etcd: command not found` after tarball install | **`sudo`** `PATH` omits `/usr/local/bin` on OL9 | Install to `/usr/local/bin` + **symlink** `/usr/bin/etcd`; use full paths in script | app-1 remote install |
| 14 | 2026-12-02 | D2 | Bootstrap exited before “start all members” (partial cache script) | Mixed old/new script during SCP iterations | Manual `systemctl start` ×3; re-run **v2** bootstrap for idempotent path | `etcdctl endpoint health` 3/3 |
| 15 | 2026-12-02 | D3 | `ssh opc@10.50.2.157` **Permission denied** from cache-1 | db nodes lack **deploy** key; need **`id_laptop_bootstrap`** on cache | SCP laptop `id_ed25519` → cache; bootstrap uses `-i` that key | cache-1 |
| 16 | 2026-12-02 | D3 | `dnf install postgresql16-*` → **404 RPM-GPG-KEY-PGDG** | PGDG moved GPG key under `/pub/repos/yum/keys/` | **`pgdg_ol9_fixup.sh`** + `rpm --import` keys URL | db-1 |
| 17 | 2026-12-02 | D3 | `GPG check FAILED` — key **0x442DF0F8** “not correct for this package” | PG16 RPMs also need **ACCC4CF8** | Dual `gpgkey=` + `pgdg_import_all_keys()` | db-1 |
| 18 | 2026-12-02 | D3 | GPG still fails with ACCC4CF8 + RPM-GPG-KEY-PGDG | Need **`PGDG-RPM-GPG-KEY-RHEL`** + `file:///etc/pki/rpm-gpg/*`; else bootstrap `gpgcheck=0` on PGDG pins only | **`pgdg_ol9_fixup.sh`** v2 + `prod_pgdg_gpg_fix_on_host.sh` | db-1 |
| 19 | 2026-12-02 | D3 | `patronictl list` → **`/v2: 404 page not found`** on all etcd endpoints | D2 runs **etcd 3.5** (v3 only); install script used **`etcd:`** + `patroni[etcd]` (v2 DCS) | **`etcd3:`** in `patroni.yml` + `patroni[etcd3]==3.3.2`; restart Patroni | db-1 patronictl |
| 20 | 2026-12-02 | D3 | `patroni` crash-loop — **no suitable DCS**; root `patronictl` OK | `/etc/patroni` was **root:root 0700** — `User=postgres` could not read `patroni.yml` | **`chown postgres:postgres /etc/patroni`** (0750); repo `install -d -o postgres` | db-1 journalctl |
| 21 | 2026-12-03 | D3 | `pg_basebackup` **password authentication failed** for `replicator` | **db-2** generated its own `secrets.env` at install; leader has db-1 passwords | Copy secrets + matching `patroni.yml`; bootstrap **`PATRONI_SECRETS_FILE`** | db-2 journal |

---

## Staging feed-forward (review before Phase C compute)

| Staging # | Prod guardrail |
|-----------|----------------|
| 6–7, 14 | PGDG on OL9 aarch64 — `scripts/linux/pgdg_ol9_fixup.sh` |
| 10 | CRLF — `.gitattributes` on `scripts/linux/**` |
| 21 | OCI S3 checksums — `s3_boto.py` |
| 4 | **cache-1 runner** — no GitHub → public SSH |

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Phase A apply partial + PowerShell/logging incidents |
| 2026-11-30 | Created empty prod build incident log |
| 2026-12-02 | D2 etcd cutover — incidents #9–#14 |