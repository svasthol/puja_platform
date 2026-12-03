# OCI prod — execution confidence (IaC + Ansible + decisions)

**Purpose:** Turn **moderate** implementation confidence into **maximum practical confidence** — every apply-sheet step has an **owner artifact**, **acceptance test**, and **rehearsal** before traffic. This doc does **not** replace [`OCI_PROD_APPLY_SHEET.md`](./OCI_PROD_APPLY_SHEET.md) or [`OCI_PRE_GOLIVE_PUNCHLIST.md`](./OCI_PRE_GOLIVE_PUNCHLIST.md); it defines **how to close execution gaps**.

**Honest ceiling:** **100%** confidence in live systems is impossible. **10/10 execution confidence** here means: *no uncoded P0 gate, no open architecture decision required for cut, one full dress rehearsal passed, and prod diff is Terraform/Ansible + git — not console improvisation.*

**SSOT fleet:** [`infra/oci/fleet.launch.yaml`](../../infra/oci/fleet.launch.yaml) · **Architecture diagram:** [`OCI_PROD_ARCHITECTURE.md`](./OCI_PROD_ARCHITECTURE.md) · **Status:** [`OCI_INFRA_STATUS.md`](./OCI_INFRA_STATUS.md)

**Last updated:** 2026-11-30

---

## Self-score rubric (target before cut)

| Score | Meaning |
|------:|---------|
| **5–6** | Specs only; manual runbook; prod Terraform/Ansible not in repo |
| **7** | `terraform plan` green for network+compute+LB; Ansible idempotent on **one** role dry-run |
| **8** | Full `apply` in prod compartment; stack health checklist green; migrate `041` on prod DB |
| **9** | Dress rehearsal (failover or restore drill); CI migrate path proven; P0 punch list signed |
| **10** | Above + staging **STG-GATE** passed + MVP go/no-go on prod URL + incident log reviewed |

---

## 1. Close open P0 **decisions** (same day, no code)

Record choices in [`OCI_PRE_GOLIVE_PUNCHLIST.md`](./OCI_PRE_GOLIVE_PUNCHLIST.md) **CI/CD decision record** and **P0-LB-HC** evidence column.

### Recommended MVP defaults (change only with ticket)

| Decision | MVP recommendation | Why |
|----------|-------------------|-----|
| **P0-LB-HC** | Keep **`/health/live`** on LB; add **synthetic `GET /health`** from ops (or OCI monitor on private jump) every 1–5m | Matches `fleet.launch.yaml`; avoids marking nodes unhealthy when DB momentarily slow; accept “LB may route to degraded” risk **in writing** in ops log |
| **P0-CI — migrate** | **Self-hosted runner on `cache-1`** (orchestrator; SSH fleet) | Keeps deploy load off app-1 API/Celery/etcd |
| **P0-CI — until runner live** | `preflight-live` stays **`if: false`**; migrate via **SSH on app-1** + `migrate.sh` | Already wired in `deploy-prod.yml` |
| **Image deploy** | **systemd + git SHA** (Phase 8 OCIR later) | Punch list day-one runtime |
| **Ops jump** | **OCI Bastion** → private `app-1` (no public SSH on app if avoidable) | P1-JUMP |

**Acceptance:** Decision table filled, dated, linked in apply sheet Phase 5.

---

## 2. Prod **Terraform** — from 0 to planable (eliminates “first time in console”)

**Goal:** Every P0-NSG rule, FD pin, and LB shape exists in git; `terraform plan` is the review artifact.

### Target layout (implemented)

```text
infra/oci/terraform/
  modules/prod_fleet/           # network + NSG + compute + FLB + buckets (single module)
  environments/production/      # wires module + phased enable_* flags
```

**Apply guide:** [`OCI_PROD_TERRAFORM.md`](./OCI_PROD_TERRAFORM.md) · **CI:** `infra-terraform-prod.yml` (`terraform validate` always; `plan` when `PRODUCTION_COMPARTMENT_OCID` set).

### Build order (do not parallelize blindly)

| Step | Module | P0 gates | Acceptance |
|------|--------|----------|------------|
| T1 | **prod_network** | P0-NSG | `terraform plan` shows all runbook §2 rules; no `0.0.0.0/0` on `:5432` |
| T2 | **prod_compute** | P0-FD | Plan shows `fault_domain` matching punch list table |
| T3 | **prod_storage** | P1-IAM, G-COST-3 | Buckets + lifecycle; policies per `OCI_OBJECT_STORAGE_IAM.md` |
| T4 | **prod_lb** | G-COST-2, P1-LB-IP, P0-LB-HC | Reserved public IP; backends; health path = decided value |
| T5 | **apply** | G-COST-1 budget | Console screenshot + `terraform output` in inventory worksheet |

### Reduce first-time complexity

1. **Import nothing on day one** — greenfield apply only.  
2. **`terraform plan` in CI** (`infra-terraform-prod.yml` on PR) before manual apply — copy staging workflow pattern.  
3. **Variable import from YAML (later):** script reads `fleet.launch.yaml` → generates `.auto.tfvars.json` (optional; manual tfvars OK for MVP).  
4. **STG-GATE first** — [`STG_TO_PROD_PIPELINE.md`](./STG_TO_PROD_PIPELINE.md): do not burn prod quota until staging exit gate is honest.

---

## 3. **Ansible** — collapse runbook §3 into idempotent roles

**Today:** one playbook [`infra/oci/ansible/playbooks/staging_python_runtime.yml`](../../infra/oci/ansible/playbooks/staging_python_runtime.yml).  
**Target:** prod inventory from Terraform outputs; roles match apply sheet phases.

### Role map (playbook order)

| Order | Role | Hosts | Replaces runbook |
|------:|------|-------|------------------|
| A1 | `common` | all | §3.1 packages, chrony, users |
| A2 | `etcd` | app-1, app-2, cache-1 | etcd 2379/2380 cluster |
| A3 | `patroni_postgres` | db-1, db-2 | §3.2 + **archive_command on primary** (not via cache-1) |
| A4 | `redis_sentinel` | cache-1, app-2 | §3.3–3.4 |
| A5 | `pgbackrest` | db-* (primary archive), cache-1 (optional scheduled backup) | §3.2 step 7–8, §3.3 |
| A6 | `haproxy_pgbouncer` | app-1, app-2 | §3.5 HAProxy :5000, PgBouncer :6432 |
| A7 | `app_runtime` | app-1, app-2 | venv, systemd: api, **3 celery workers + beat on app-1**, admin :3000 |
| A8 | `github_runner` | **cache-1** | P0-CI orchestrator + SSH to app-* |

### Acceptance per role

- **Patroni:** `patronictl list` — one leader; **db-1 ↔ db-2** replication (requires NSG T1).  
- **etcd:** `etcdctl endpoint health` — 3/3.  
- **Redis:** `redis-cli INFO replication` on primary + replica.  
- **App:** `curl -sS http://127.0.0.1:8000/health/live`; Celery **money** unit includes `reconcile`.  
- **pgBackRest:** `archive-push` from **current primary**; first `backup` + **P1-RESTORE** drill.

### First-time complexity killer: **staging-shaped rehearsal**

| Option | Cost | Confidence gain |
|--------|------|-----------------|
| **A. Mini lab** (2 app + 1 db, no LB) in **staging compartment** | Low | Proves Patroni+etcd+Redis once |
| **B. Full prod apply in prod compartment** (no DNS cut) | Medium | Highest fidelity |
| **C. Manual runbook once, then Ansible encodes** | Time | Acceptable only if every step is screen-recorded → playbook |

**Recommendation:** **B** for prod cut (you need prod compartment anyway); optional **A** if team is new to Patroni.

---

## 4. **CI/CD** — match staging closure pattern

| Deliverable | Staging status | Prod target |
|-------------|----------------|-------------|
| Self-hosted runner | `stg-aio-1` ✅ | **`cache-1`**, label `self-hosted, Linux, ARM64, production` |
| `deploy-prod.yml` | preflight repo only ✅ | Add job: `runs-on: [self-hosted, Linux, ARM64, production]`, `migrate.sh`, rolling `systemctl restart` |
| `preflight-live` | disabled ✅ | Enable when runner + secrets on private `:5000` |
| `production.api.env.example` + `validate_api_env.py --strict-prod` | staging only | P1-ENV — copy pattern from `staging.api.env.example` |

**Acceptance:** One **workflow_dispatch** migrate on prod DB (empty or clone) from runner; green log archived.

---

## 5. **Dress rehearsal checklist** (8 → 10 on rubric)

Run **before** DNS points to prod (private IP / hosts file OK).

| # | Drill | Proves |
|---|--------|--------|
| R1 | `bash scripts/migrate.sh` through **041** via HAProxy :5000 | P0-MIG, CI path |
| R2 | Paid booking smoke (Razorpay test) + webhook | LB :8000, WAF detection |
| R3 | Admin `https://admin.<domain>` (or `/etc/hosts`) | LB :3000, P0-ADM |
| R4 | Stop **app-1** beat → start on **app-2** | P1-BEAT |
| R5 | `pgbackrest restore` to scratch volume | P1-RESTORE |
| R6 | *(Optional)* Stop one etcd member — cluster writable | P0-FD / etcd |
| R7 | MVP go/no-go A–F on prod URL | Product gate |

---

## 6. PM / CSV alignment

Add or complete rows in [`Mana_Guruji_OCI_PM_Tracker_Production.csv`](./project_pm/Mana_Guruji_OCI_PM_Tracker_Production.csv):

| ID | Task | Blocks cut? |
|----|------|-------------|
| PRD-IAC-001 | prod_network + compute + lb Terraform | Yes |
| PRD-ANS-001 | Ansible roles A1–A7 | Yes |
| PRD-CI-001 | Runner on cache-1 + SSH fleet + deploy-prod migrate | Yes (for routine deploys) |
| PRD-ENV-001 | `production.api.env.example` + strict-prod | Yes (config errors) |
| PRD-REH-001 | Dress rehearsal R1–R5 logged | Yes |

---

## 7. What **not** to do (false confidence)

- Applying prod VMs in Console **without** FD pins → redo P0-FD.  
- Skipping **db ↔ db :5432** NSG → Patroni never replicates.  
- Enabling `preflight-live` on **hosted** runners → false green / false red.  
- Single Celery worker **without** `reconcile` → REL-005 silent failure (staging systemd is correct; prod must use **split** units).  
- Treating TDS ops doc §1 as first-cut `.env` → NO-GO (use go/no-go A3/A6).

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Initial: rubric, Terraform/Ansible/CI/rehearsal path to max execution confidence |