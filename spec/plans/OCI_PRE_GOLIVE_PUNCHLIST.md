# OCI production — pre-go-live punch list (implementation gates)

**Purpose:** Single checklist so **infra implementation** matches SSOT. **No prod cut** until every **P0** row is **Done** with evidence. Agents and humans use this **with** [`OCI_PROD_APPLY_SHEET.md`](./OCI_PROD_APPLY_SHEET.md) — apply phases must not skip gates here.

**SSOT pair:** [`infra/oci/fleet.launch.yaml`](../../infra/oci/fleet.launch.yaml) + [`OCI_COMPUTE_FLEET.md`](./OCI_COMPUTE_FLEET.md)

**Related:** [`OCI_COST_GUARDRAILS.md`](./OCI_COST_GUARDRAILS.md) · [`WAF_EDGE_TRAFFIC.md`](./WAF_EDGE_TRAFFIC.md) · [`STG_TO_PROD_PIPELINE.md`](./STG_TO_PROD_PIPELINE.md) · [`MVP_GO_NO_GO_CHECKLIST.md`](./MVP_GO_NO_GO_CHECKLIST.md)

**Last updated:** 2026-11-30

---

## How to use

1. Complete [`OCI_PROD_APPLY_SHEET.md`](./OCI_PROD_APPLY_SHEET.md) phases in order.
2. Before marking a phase **Done**, satisfy every punch-list item mapped to that phase.
3. Record evidence (Console screenshot, `terraform output`, command output path, PR link) in the **Evidence** column or ops log.
4. **`dev` → `main`** promotion only after **P0** + MVP go/no-go — not when punch-list alone is green on paper.

**Day-one runtime (explicit):** **systemd + venv + git ref pin** on app nodes (same pattern as staging). **OCIR/containers** = Phase 8 — do not block MVP on image pipeline.

---

## P0 — Blockers (must be done before prod cut)

| ID | Item | Apply sheet | Implementation / evidence |
|----|------|-------------|---------------------------|
| **P0-FD** | **Fault-domain rules** — (1) `db-1` ≠ `db-2` FD; (2) **etcd + Sentinel hosts** (`app-1`, `app-2`, `cache-1`) each in a **different** FD; (3) **Redis primary** (`cache-1`) ≠ **replica** (`app-2`) FD. Values in `fleet.launch.yaml` → Terraform `oci_core_instance` | 0.3 | Console → each instance FD; or `terraform output fault_domains`. Hyderabad = **single AD** — FD is only anti-affinity. |
| **P0-NSG** | **Data-tier paths in NSGs** — etcd **2380** peer; **2379** **Patroni `db-*`→etcd**; Redis **`cache-1`↔`app-2` :6379**; **Patroni `db-*`↔`db-*` :5432** (+ **:8008** REST); **LB→`app-*` :3000** (admin). See runbook §2 | 0.2 | NSG rule screenshot or Terraform plan excerpt |
| **P0-MIG** | **Full SQL migrate chain** — use **`bash scripts/migrate.sh`** (runs manifest through **`apply_migration_041.py`**). **Do not** stop at `apply_migrations_028_032.py` alone | 3.x, D.2 | `python scripts/sql_migrate_manifest.py` lists steps; after run: `check_tds_readiness.py --strict` |
| **P0-CI** | **Prod migrate/preflight** — self-hosted runner on **`cache-1`** (orchestrator), labels `production`; SSH to app-*; `DATABASE_ADMIN_URL` → HAProxy **:5000**; NSG **HAPXY-D** + **SSH-DEP** | 5.1–5.3 | [`PROD_RUNNER_CACHE1_INSTALL.md`](./PROD_RUNNER_CACHE1_INSTALL.md) + `verify_prod_runner_connectivity.sh`; one green `db_migrate_only` |
| **P0-ADM** | **Admin UI placement** — Next.js on **`app-1` + `app-2`** (`admin_ui`, `:3000`), LB **hostname rule** `admin.<domain>`; `NEXT_PUBLIC_API_URL` = `https://api.<domain>/v1` | 6.2, 4.4 | `fleet.launch.yaml` lists `admin_ui`; systemd `mana-guruji-admin.service` on both app nodes |
| **P0-COST** | **G-COST-1..4** live — Budget alert, LB min=max **10 Mbps**, Object Storage **lifecycle** on `pg-backups`, WAF attached (detection minimum) | 0.0, 0.4, 0.5, 4.7 | [`OCI_COST_GUARDRAILS.md`](./OCI_COST_GUARDRAILS.md) §9 checklist |
| **P0-LB-HC** | **Decide** LB health check: keep `/health/live` (liveness only) **or** switch to `/health` (DB+Redis+sweep). If keeping live, document **accepted risk** that LB may route to degraded pods | 0.4 | Screenshot of listener health check; note in ops log |

---

## P1 — Required before traffic / within 7 days of cut

| ID | Item | Apply sheet | Implementation / evidence |
|----|------|-------------|---------------------------|
| **P1-REDIS** | **Redis failover posture (MVP)** — static `REDIS_URL` → cache-1; manual re-point + restart API/workers/beat (no Sentinel in app) | 1.2, 4.1 | [`OCI_PROD_MANUAL_RUNBOOK.md`](./OCI_PROD_MANUAL_RUNBOOK.md); optional staging drill |
| **P1-BEAT** | **RedBeat single leader** — default app-1; if app-1 lost, start beat on **app-2** only (see Redis MVP runbook + runbook §3.5) | 4.3 | `systemctl` evidence in ops log |
| **P1-JUMP** | **Ops access** — prefer **OCI Bastion** (no public IP on app nodes). Else SSH jump via **`app-1`**. **Not** “bastion provisioned” unless Bastion service or bastion host is in fleet YAML | Phase 0–4 | NSG: operators → Bastion or jump :22; no public `:5432` |
| **P1-IAM** | **pg-backups bucket required** (not optional); lifecycle; Service Gateway for backup upload | 0.5, 0.5b | Fix IAM doc; `verify_staging_storage.py --strict` on prod |
| **P1-WAF** | WAF **enforce** after detection window; webhook + WS allowlists per [`WAF_EDGE_TRAFFIC.md`](./WAF_EDGE_TRAFFIC.md) | 4.7 | Razorpay test webhook + one WS booking after enforce |
| **P1-ENV** | `deploy/env/production.api.env.example` + `validate_api_env.py --strict-prod` | 4.1 | Validator exit 0 on prod `api.env` |
| **P1-RESTORE** | **pgBackRest restore drill** — after first full backup (apply 1.4), restore to disposable volume or scratch host **before** production traffic | 1.4 | `pgbackrest restore` log + `psql` spot-check; ops log entry |
| **P1-LB-IP** | **Reserved public IP** on Flexible LB so DNS stays stable across LB recreate | 0.4, 0.6 | Console: reserved IP attached to LB |

---

## P2 — Hardening (post-cut or pre-festival)

| ID | Item | Notes |
|----|------|-------|
| **P2-OCIR** | `build-push.yml` + rolling deploy by digest | Reconcile with systemd → container migration plan |
| **P2-SENTINEL** | App/Celery **Sentinel-aware Redis URL** (or managed OCI Cache with documented failover) | Removes P1 manual re-point |
| **P2-KYC** | KYC bucket versioning / retention line for DPDP ops | IAM + legal owner |
| **P2-BOOT-VPU** | Boot volumes Lower-Cost (0 VPU) if cost review demands | **After** P0; small savings |
| **P2-BUDGET-ACTION** | Budget alert → on-call phone; optional compartment **quotas** on block storage | Budgets do not hard-stop spend |

---

## Fault-domain target (Terraform must implement)

Single AD: `aeXz:AP-HYDERABAD-1-AD-1`. OCI names `FAULT-DOMAIN-1` … `3`.

**Rules (Terraform must satisfy all three):**

1. `db-1` and `db-2` on **different** FDs (Patroni).
2. **Each** of `app-1`, `app-2`, `cache-1` (etcd + Sentinel members) on a **different** FD — survives loss of any single FD without losing etcd quorum.
3. **Redis primary** (`cache-1`) and **replica** (`app-2`) on **different** FDs.

| Host | Target FD | Rationale |
|------|-----------|-----------|
| `db-1` | **FAULT-DOMAIN-1** | Patroni primary (may share FD with `cache-1` — survivable) |
| `cache-1` | **FAULT-DOMAIN-1** | Redis primary + etcd + Sentinel + pgBackRest |
| `db-2` | **FAULT-DOMAIN-2** | Patroni standby — ≠ `db-1` FD |
| `app-1` | **FAULT-DOMAIN-2** | etcd + Sentinel (shares FD with `db-2` — PG standby loss correlated; etcd quorum retained) |
| `app-2` | **FAULT-DOMAIN-3** | Redis **replica** + etcd + Sentinel — ≠ `cache-1` FD |

Adjust only via PR updating **`fleet.launch.yaml`** + this table.

---

## Redis MVP (static URL — honest HA)

| Component | MVP behaviour |
|-----------|----------------|
| **Runtime** | `REDIS_URL=redis://<cache-1-private-ip>:6379/0` (+ `REDIS_DB_*` indices) |
| **Failover** | Ansible/Sentinel may promote replica; **apps do not auto-follow** |
| **Runbook** | On failover: point `REDIS_URL` at new primary, restart API + **all** celery worker units. **Beat:** if **app-1** is up → beat on app-1 only; if **app-1** is down → **stop** beat on app-1 when back, **start** `mana-guruji-celery-beat` on **app-2** (never two beats) |
| **Post-MVP** | Sentinel URI support or OCI Cache + documented client |

---

## CI/CD decision record (fill before Phase 5)

**How to reach max execution confidence:** [`OCI_PROD_EXECUTION_CONFIDENCE.md`](./OCI_PROD_EXECUTION_CONFIDENCE.md) (IaC + Ansible + rehearsal rubric).

| Field | Chosen option (circle one) — *MVP recommendation in italics* |
|-------|----------------------------------------------------------------|
| Prod migrate runs on | **Self-hosted runner on cache-1** (orchestrator) / legacy app-1 runner / Manual — *default: **cache-1*** |
| `deploy-prod.yml` `preflight-live` | **Disabled** until runner / tunnel / **Uses self-hosted** — *keep disabled until prod runner registered* |
| Image deploy | **systemd + git SHA** (MVP) / OCIR digest (date: ______) — *default: **systemd + git SHA*** |
| P0-LB-HC | **`/health/live` on LB** (document risk) / **`/health` on LB** — *default: **live** + synthetic full `/health`* |
| Ops jump | **OCI Bastion** / SSH on app-1 public IP — *default: **Bastion*** |

---

## Sign-off (P0 complete)

| Role | Name | Date | P0 all Done? |
|------|------|------|--------------|
| Infra / Terraform | | | ☐ |
| Ops / runbook | | | ☐ |
| Engineering (migrate manifest) | | | ☐ |
| Product / go-no-go | | | ☐ |

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Created from architecture review: FD, migrate 041, CI reachability, admin UI, Redis MVP, cost/WAF cross-refs |
| 2026-11-30 | **P0-FD fix:** `cache-1` → FD-1 (etcd quorum + Redis split); **P0-NSG**, **P1-RESTORE**, **P1-LB-IP** |
| 2026-11-30 | NSG: db replication + admin :3000; TDS doc MVP OFF banner; Patroni WAL archive on primary; `OCI_DEPLOYMENT_PLAN` legacy banner |