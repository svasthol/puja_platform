# Phase D2 — etcd (canonical / production path)

**SSOT:** [`OCI_ETCD_PATRONI.md`](./OCI_ETCD_PATRONI.md) · fleet: **app-1, app-2, cache-1**

**Rule:** Install from **cache-1 only** (same pattern as G2 deploy runner). **Do not** require git on app nodes for D2.

---

## Why this path

| Wrong (avoid) | Right |
|----------------|-------|
| `cd /opt/mana-guruji` on app as `opc` | **`mana-guruji` home is `750`** — clone happens in **Phase F** |
| Install etcd separately on 5 SSH sessions from laptop | **One script on cache-1** pushes etcd to app-1/app-2 via deploy SSH |
| Different `ETCD_INITIAL_CLUSTER` per node | **Identical cluster line** on all 3 (enforced by `prod_etcd_install_member.sh`) |

---

## Prerequisites

| # | Check |
|---|--------|
| 1 | Bastion session active → `prod-bastion.config.ps1` updated |
| 2 | **G2 done:** `ssh opc@10.50.1.167 hostname` works **from cache-1** |
| 3 | **D1 done:** `/var/lib/postgresql` mounted on db-1 + db-2 |
| 4 | **Part 1 done:** `chronyd` on app-1, app-2, cache-1 |
| 5 | **Egress:** nodes can `curl` `github.com` (NAT) — etcd binary install |

**OL9 aarch64:** no `etcd` RPM; script installs **etcd v3.5.16** from GitHub if `dnf` fails.

---

## Steps (operator)

### 1. Laptop → cache-1 only

```powershell
cd C:\OM\Guruji\mana_guruji\puja_platform
.\infra\oci\scripts\Connect-ProdFleet.ps1 cache-1
```

### 2. Put new scripts on cache-1 (one-time)

If `git pull` does not show the scripts yet, copy from laptop via **two** cache sessions or paste files with `nano` into:

- `/opt/mana-guruji/src/puja_platform/scripts/linux/prod_etcd_install_member.sh`
- `/opt/mana-guruji/src/puja_platform/scripts/linux/prod_etcd_bootstrap_from_cache1.sh`

(chmod `+x` both)

If you **copied from Windows** (SCP) and see `env: 'bash\r': No such file or directory`:

```bash
sed -i 's/\r$//' scripts/linux/prod_etcd_*.sh
```

### 3. Run bootstrap

```bash
cd /opt/mana-guruji/src/puja_platform
./scripts/linux/prod_etcd_bootstrap_from_cache1.sh
```

**Success:** script prints `OK — D2 etcd complete (3/3)`.

### 4. Evidence (screenshot or log line)

```bash
export ETCDCTL_API=3
etcdctl endpoint health \
  --endpoints=http://10.50.1.167:2379,http://10.50.1.207:2379,http://10.50.2.144:2379
```

Update [`PROD_IMPLEMENTATION_TRACKER.md`](./PROD_IMPLEMENTATION_TRACKER.md) D sub-note when done.

---

## If bootstrap fails

### `dial tcp …:2380: no route to host`

Usually **host firewalld** on OL9 (not missing VCN routing). From **app-1**:

```bash
sudo firewall-cmd --permanent --add-port=2379/tcp --add-port=2380/tcp
sudo firewall-cmd --reload
timeout 2 bash -c 'echo >/dev/tcp/10.50.1.207/2380' && echo OK app-2
timeout 2 bash -c 'echo >/dev/tcp/10.50.2.144/2380' && echo OK cache-1
```

Repeat on **app-2** and **cache-1**. New installs do this via `prod_etcd_install_member.sh`.

If probes still fail: Console → NSGs → confirm **ETCD-A-A**, **ETCD-P-D**, **ETCD-D-A** (see [`OCI_PROD_NSG_MATRIX.md`](./OCI_PROD_NSG_MATRIX.md)); `terraform apply` if rules were never applied.

### systemd `timeout was exceeded` on first member

etcd was started **before** peers existed and `Type=notify` waited for quorum. Re-bootstrap uses **deferred start** (config all nodes, then `systemctl start` together).

### Clean retry (after a failed boot)

On **each** etcd node:

```bash
sudo systemctl stop etcd
sudo rm -rf /var/lib/etcd/*
```

Then re-run bootstrap from cache-1.

```bash
ssh opc@10.50.1.167 'sudo journalctl -u etcd -n 50 --no-pager'
```

Log row in [`PROD_BUILD_INCIDENTS.md`](./PROD_BUILD_INCIDENTS.md).

**Do not** start Patroni (D3) until etcd is 3/3.

---

## Change log

| Date | Change |
|------|--------|
| 2026-12-02 | D2 **Done** — 3/3 health; tracker + PM **PRD-D2-001** + incidents #9–#14 |
| 2026-12-03 | Canonical cache-1 orchestrated D2 |