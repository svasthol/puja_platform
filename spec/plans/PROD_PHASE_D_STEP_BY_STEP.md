# Phase D — data stack (layman walkthrough)

**Goal:** Running **etcd**, **Patroni/Postgres 16**, **Redis**, **Sentinel**, **HAProxy :5000**, **PgBouncer :6432** on the prod fleet so Phase E (DB bootstrap + migrate) can run.

**Time:** Multiple sessions (1–3 days); do **not** rush Patroni/etcd.

**SSOT:** [`OCI_PROD_MANUAL_RUNBOOK.md`](./OCI_PROD_MANUAL_RUNBOOK.md) §3 · [`OCI_ETCD_PATRONI.md`](./OCI_ETCD_PATRONI.md) · [`OCI_REDIS_DOCKER_PROD.md`](./OCI_REDIS_DOCKER_PROD.md)

**G2 done:** Bastion → cache-1; deploy SSH cache → apps.

---

## Fleet IPs (copy-paste)

| Host | IP | SSH from laptop |
|------|-----|-----------------|
| **cache-1** | `10.50.2.144` | `Connect-ProdFleet.ps1 cache-1` |
| **db-1** | `10.50.2.157` | `Connect-ProdFleet.ps1 db-1` (Bastion → cache → db; **ssh-agent**) |
| **db-2** | `10.50.2.246` | `Connect-ProdFleet.ps1 db-2` (same) |
| **app-1** | `10.50.1.167` | `Connect-ProdFleet.ps1 app-1` (cache → deploy key) |
| **app-2** | `10.50.1.207` | `Connect-ProdFleet.ps1 app-2` |

**db-1 / db-2 from Windows:** Bastion session targets **cache-1**. Script hops **cache → db** using **`~/.ssh/id_laptop_bootstrap`** on cache (one-time copy of your laptop `id_ed25519`, `chmod 600`). Remove after Phase D. Apps use **deploy key** on cache instead.

**Alternative:** New Bastion **session per db host** + paste session OCID into `prod-bastion.config.ps1` (direct connect, no hop).

On **cache-1**, app SSH uses `~/.ssh/config` + deploy key (G2).

---

## What you are building (order matters)

```text
D0  Base packages on all 5 hosts
D1  db-1/db-2: mount 100 GB data disk → /var/lib/postgresql
D2  etcd cluster (app-1 + app-2 + cache-1) — BEFORE Patroni
D3  PostgreSQL 16 + PostGIS + Patroni on db-1, db-2
D4  HAProxy :5000 on app-1 and app-2 (same config file)
D5  Redis Docker on cache-1
D6  Redis replica on app-2 + Sentinel on all three
D7  PgBouncer :6432 on app-1, app-2
D8  Smoke tests (this doc § Smoke)
```

**Phase E** (separate): `bootstrap.sh`, `migrate.sh`, roles — only after D8 passes.

---

## D0 — Base packages (every host once)

SSH to **each** host (five sessions). On each:

```bash
sudo dnf -y update
sudo dnf -y install git jq vim curl tar chrony
sudo systemctl enable --now chronyd
hostname   # confirm app-1, app-2, db-1, db-2, cache-1
```

**App nodes only:**

```bash
sudo useradd -r -m -d /opt/mana-guruji -s /bin/bash mana-guruji 2>/dev/null || true
```

☐ All five hostnames correct.

---

## D1 — DB data volumes (db-1, db-2 only)

Terraform **attached** 100 GB volumes; you must **mount** them.

On **db-1**, then repeat on **db-2**:

```bash
lsblk
# Expect a 100G disk (often /dev/sdb) not mounted.

sudo mkfs.xfs /dev/sdb    # ONLY if no filesystem yet — if unsure, paste lsblk output first
sudo mkdir -p /var/lib/postgresql
echo '/dev/sdb /var/lib/postgresql xfs defaults,nofail 0 2' | sudo tee -a /etc/fstab
sudo mount -a
df -h /var/lib/postgresql
sudo chown postgres:postgres /var/lib/postgresql 2>/dev/null || sudo chown opc:opc /var/lib/postgresql
```

☐ `df -h` shows ~100G on `/var/lib/postgresql` on **both** db nodes.

**Layman rule:** If `lsblk` is confusing, stop and paste output before `mkfs`.

---

## D2 — etcd (3 members) — **canonical: from cache-1**

**Read:** [`PROD_D2_ETCD_CANONICAL.md`](./PROD_D2_ETCD_CANONICAL.md) (production path; matches G2 orchestrator model).

**You do not** log into app-1 to clone git for D2. **`mana-guruji` user home is not for `opc`** until Phase F.

**One command on cache-1:**

```bash
cd /opt/mana-guruji/src/puja_platform
chmod +x scripts/linux/prod_etcd_bootstrap_from_cache1.sh
./scripts/linux/prod_etcd_bootstrap_from_cache1.sh
```

☑ **3/3** `etcdctl endpoint health` — **2026-12-02** (app-1, app-2, cache-1; etcd **v3.5.16** binary on OL9 aarch64). Details: [`OCI_ETCD_PATRONI.md`](./OCI_ETCD_PATRONI.md).

---

## D3 — PostgreSQL 16 + Patroni (db-1, db-2) — **canonical: from cache-1**

**Read:** [`PROD_D3_PATRONI_CANONICAL.md`](./PROD_D3_PATRONI_CANONICAL.md)

**Prereq:** D2 etcd 3/3; D1 volumes mounted; cache-1 → db SSH works.

```bash
cd /opt/mana-guruji/src/puja_platform
chmod +x scripts/linux/prod_patroni_bootstrap_from_cache1.sh
./scripts/linux/prod_patroni_bootstrap_from_cache1.sh
```

**Acceptance:**

```bash
ssh opc@10.50.2.157 'sudo -u postgres patronictl -c /etc/patroni/patroni.yml list'
# One Leader, one Replica
```

☐ One leader. Runbook: [`OCI_PROD_MANUAL_RUNBOOK.md`](./OCI_PROD_MANUAL_RUNBOOK.md) §3.2.

**Later on leader only:** `archive_mode` + `pgbackrest` (Phase D hardening / punch list **P1-RESTORE**).

---

## D4 — HAProxy :5000 (app-1 AND app-2)

**Orchestrate from cache-1 only** — HAProxy is **not** installed on cache. Every `haproxy` / `systemctl` command must run **on app nodes via SSH** (`~/.ssh/config` → `id_ed25519_prod_deploy`).

**OL9 note:** `haproxy.service` loads **`/etc/haproxy/haproxy.cfg` and `/etc/haproxy/conf.d/`**. A syntax-only check of the main file is **not** enough. Use **`scripts/linux/prod_haproxy_install_app.sh`** (systemd drop-in + empty/parked `conf.d`) or validate with both paths / drop-in.

**Recommended (both apps, same IPs):**

```bash
# On cache-1 — install script once per app (scp script from laptop if not in repo on cache)
for ip in 10.50.1.167 10.50.1.207; do
  scp scripts/linux/prod_haproxy_install_app.sh opc@"${ip}":/tmp/
  ssh opc@"${ip}" 'sed -i "s/\r$//" /tmp/prod_haproxy_install_app.sh; sudo bash /tmp/prod_haproxy_install_app.sh 10.50.2.157 10.50.2.246'
done
```

Manual equivalent: copy [`deploy/production/haproxy.cfg.example`](../../deploy/production/haproxy.cfg.example) → `/etc/haproxy/haproxy.cfg`, replace:

| Placeholder | Value |
|-------------|--------|
| `<db-1-private-ip>` | `10.50.2.157` |
| `<db-2-private-ip>` | `10.50.2.246` |

Then enable (after drop-in / conf.d per script):

```bash
sudo systemctl enable --now haproxy
sudo ss -lntp | grep 5000
```

**From cache-1 (runner path):**

```bash
timeout 3 bash -c 'echo >/dev/tcp/10.50.1.167/5000' && echo OK
```

☐ Port **5000 listening** on both apps; cache → app-1:5000 **OK** when Patroni + HAProxy healthy.

---

## D5 — Redis primary (cache-1)

1. Create password file:

```bash
openssl rand -base64 32 | sudo tee /etc/mana-guruji/redis.requirepass
sudo chmod 600 /etc/mana-guruji/redis.requirepass
sudo mkdir -p /etc/mana-guruji
```

2. Run install script (from repo on cache-1):

```bash
cd /opt/mana-guruji/src/puja_platform
# git pull if script missing locally
sudo bash deploy/production/install_redis_docker_cache1.sh
```

☐ `docker ps` shows `mana-guruji-redis`; `PING` → `PONG`.

Save password for app `REDIS_URL` in Phase F.

---

## D6 — Redis replica + Sentinel

**app-2:** replica of `10.50.2.144:6379` (Redis replica config or second container — see [`OCI_REDIS_DOCKER_PROD.md`](./OCI_REDIS_DOCKER_PROD.md)).

**Sentinel:** processes on **app-1**, **app-2**, **cache-1** monitoring master `10.50.2.144:6379`.

☐ `redis-cli -p 26379` sentinel masters shows prod master (after Sentinel installed).

---

## D7 — PgBouncer :6432 (app-1, app-2)

1. `sudo dnf -y install pgbouncer` (or PGDG package)
2. Example: [`deploy/production/pgbouncer.ini.example`](../../deploy/production/pgbouncer.ini.example)
3. Pool to `127.0.0.1:5000` (through HAProxy to primary).
4. Listen `127.0.0.1:6432` only.

☐ `ss -lntp | grep 6432` on each app node.

---

## D8 — Smoke (after D2–D7)

On **cache-1**:

```bash
export PROD_APP1_SSH=opc@10.50.1.167 PROD_APP2_SSH=opc@10.50.1.207 PROD_HAPROXY_HOST=10.50.1.167
ssh opc@10.50.1.167 hostname
ssh opc@10.50.1.207 hostname
nc -z -w 3 10.50.1.167 5000 && echo HAProxy OK
```

On **db-1** (as postgres/patroni user):

```bash
patronictl list
```

☐ Phase **D Done** when: etcd 3/3, Patroni 1 leader, HAProxy :5000 from cache, Redis PONG.

---

## What is **not** in Phase D

| Item | Phase |
|------|--------|
| `bootstrap.sh`, Alembic migrate | **E** |
| API systemd, `api.env` | **F** |
| Public LB + DNS | **H** |

---

## When stuck

| Symptom | Check |
|---------|--------|
| etcd won’t form quorum | NSG **2379/2380** between app + cache NSGs |
| Patroni no leader | etcd health first; logs `journalctl -u patroni` |
| HAProxy no :5000 | `systemctl status haproxy`; config syntax `haproxy -c -f /etc/haproxy/haproxy.cfg` |
| cache → app:5000 fail | NSG **HAPXY-D**; HAProxy running |

Log surprises → [`PROD_BUILD_INCIDENTS.md`](./PROD_BUILD_INCIDENTS.md).

---

## Change log

| Date | Change |
|------|--------|
| 2026-12-01 | Initial Phase D layman walkthrough |