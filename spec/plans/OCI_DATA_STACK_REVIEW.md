# PostgreSQL HA + HAProxy + PgBouncer — plan review (honest)

**SSOT:** [`OCI_PROD_MANUAL_RUNBOOK.md`](./OCI_PROD_MANUAL_RUNBOOK.md) · [`OCI_ETCD_PATRONI.md`](./OCI_ETCD_PATRONI.md) · [`fleet.launch.yaml`](../infra/oci/fleet.launch.yaml)

---

## Verdict (executive)

| Layer | Plan quality | “Perfect” in git? |
|-------|----------------|-------------------|
| **Postgres + Patroni + PostGIS** on db-1/db-2 | **Correct architecture** (2 nodes, etcd quorum, FD split) | **Procedure only** — no Ansible/pg role in repo yet |
| **HAProxy :5000** | **Correct role** (route to **primary** only) | **Gap:** example `haproxy.cfg` not committed — must be added at install |
| **PgBouncer :6432** | **Correct** (transaction pool → :5000; migrate **bypasses** 6432) | **Gap:** `pgbouncer.ini` not in repo |
| **etcd** | **Correct** 3-member layout | NSG matrix updated; **install** still manual |
| **Redis** | **Docker on cache-1** documented | Script added; **Sentinel/replica** still manual |

**Planning is sound; production “perfect” = after install + `patronictl list` + migrate smoke + HAProxy points at leader only.**

---

## PostgreSQL primary / replica (Patroni)

**What we intend**

- **db-1** + **db-2**: PG **16** + PostGIS on **100 GB** volumes.  
- **Patroni** elects **one leader**, one sync/async replica.  
- Replication **5432** + Patroni REST **8008** — NSG **db↔db** + app→db.  
- **Superuser** in Vault; app uses **`puja_app`** / **`puja_migrate`** roles.

**Checks before sign-off**

```bash
patronictl list                    # one Leader
psql -h <leader> -c "SELECT pg_is_in_recovery();"  # false on leader, true on replica
```

**Residual gaps**

| Gap | Mitigation |
|-----|------------|
| No pinned OL9 PGDG repo URL in git | Pin mirror in Ansible **A3** |
| Failover not rehearsed | Punch **P1-RESTORE** + optional Patroni switchover drill |
| `archive_command` only on leader | Re-check after **every** failover |

---

## HAProxy (:5000)

**What we intend**

- Listen on **app-1** and **app-2** `:5000`.  
- Backends: **db-1:5432** and **db-2:5432**.  
- Health: **Patroni-aware** — prefer HTTP check on Patroni **:8008** `/master` or `/replica`, **not** blind TCP-only (risk: route to replica).

**Minimal pattern (to commit at install)**

```text
# Concept — tune for Patroni 3.x REST paths on your version
frontend pg_front
  bind *:5000
  default_backend pg_back

backend pg_back
  mode tcp
  option httpchk GET /master
  http-check expect status 200
  server db1 <db-1-ip>:5432 check port 8008
  server db2 <db-2-ip>:5432 check port 8008 backup
```

*(Exact `httpchk` path depends on Patroni REST — verify against installed Patroni docs.)*

**Residual gaps**

| Gap | Risk | Mitigation |
|-----|------|------------|
| No committed config file | Wrong backend after failover | Add `deploy/production/haproxy.cfg.example` at install time |
| Two HAProxy instances | Config drift app-1 vs app-2 | Same file via Ansible; reload both |
| Migrate uses :5000 | Good — must hit **primary** | `DATABASE_ADMIN_URL` secret |

---

## PgBouncer (:6432)

**What we intend**

- **Local only** on each app node (`127.0.0.1:6432`).  
- **Transaction pooling** → `127.0.0.1:5000` (HAProxy).  
- **`DATABASE_URL`** in `api.env`: `puja_app@127.0.0.1:6432`.  
- **Migrations** use **:5000** / `puja_migrate` — never through pool.

**Checks**

```bash
psql "postgresql://puja_app@127.0.0.1:6432/Mana_Guruji" -c "select 1"
# SHOW POOLS; via pgbouncer admin if enabled
```

**Residual gaps**

| Gap | Mitigation |
|-----|------------|
| Pool mode / prepared statements | Keep **transaction** mode; app uses psycopg3 patterns already |
| No example `pgbouncer.ini` in repo | Add at Ansible **A6** |

---

## End-to-end traffic (sanity)

```text
Mobile/LB → app:8000 (API)
         → app:6432 (PgBouncer) → app:5000 (HAProxy) → db-leader:5432

migrate (cache runner) → app:5000 → db-leader:5432

App → cache:6379 (Redis Docker)
```

NSG rows support this — see [`OCI_PROD_NSG_MATRIX.md`](./OCI_PROD_NSG_MATRIX.md).

---

## What “utmost clear only” means in practice

You **do** have a clear **written** plan consistent with the app (`fleet.launch.yaml` URLs, migrate 041, cost guardrails).

You **do not** yet have:

- Automated install proving it on prod hardware  
- Committed HAProxy/PgBouncer templates (recommended next small commit)  
- pgBackRest IAM applied ([`OCI_PGBACKREST_BACKUP_IAM.md`](./OCI_PGBACKREST_BACKUP_IAM.md))  
- Redis Docker **executed** on cache-1 ([`OCI_REDIS_DOCKER_PROD.md`](./OCI_REDIS_DOCKER_PROD.md))

That is normal pre-apply state — not a design flaw.

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Honest HA stack review + HAProxy health note |