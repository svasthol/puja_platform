# Production implementation — where to start, phases, tracking

**Start here** after reading [`OCI_PROD_ARCHITECTURE.md`](./OCI_PROD_ARCHITECTURE.md).  
**Gate:** **STG-GATE** — production CSV row **STG-GATE** = **Completed** before Phase 0 spend ([`STG_TO_PROD_PIPELINE.md`](./STG_TO_PROD_PIPELINE.md)).

**You are good to start** when STG-GATE is honest + prod compartment planned. **You are not “live”** until Phase 7 sign-off.

---

## Where to start (literal order)

| Step | Who | Action |
|------|-----|--------|
| **0** | PM | Open [`Mana_Guruji_OCI_PM_Tracker_Production.csv`](./project_pm/Mana_Guruji_OCI_PM_Tracker_Production.csv) — set **STG-GATE** / **INC-REVIEW** |
| **1** | Ops | Read [`STAGING_TERRAFORM_LESSONS_FOR_PROD.md`](./STAGING_TERRAFORM_LESSONS_FOR_PROD.md) |
| **2** | Ops | Phase 0 manual: compartment `mana-guruji-production`, budget ₹15k, confirm **9 OCPU** A1 quota |
| **3** | Ops | Laptop: `infra\oci\scripts\Set-OciConfig.ps1` |
| **4** | Ops | `infra\oci\terraform\environments\production` — copy `terraform.tfvars.example` → phased Phase **A** (`enable_compute=false`, `enable_load_balancer=false`) |
| **5** | Ops | `terraform init` → `plan` → **apply** Phase A → update [`OCI_INFRA_STATUS.md`](./OCI_INFRA_STATUS.md) |
| **6** | Ops | **Manual IAM** — [`OCI_OBJECT_STORAGE_IAM.md`](./OCI_OBJECT_STORAGE_IAM.md) + [`OCI_PGBACKREST_BACKUP_IAM.md`](./OCI_PGBACKREST_BACKUP_IAM.md) |
| **7** | Ops | Phase B Terraform (compute) → fill [`OCI_COMPUTE_FLEET.md`](./OCI_COMPUTE_FLEET.md) inventory |
| **8** | Ops | Bastion → data/app stack per [`OCI_PROD_MANUAL_RUNBOOK.md`](./OCI_PROD_MANUAL_RUNBOOK.md) + `deploy/production/*` |
| **9** | Ops | [`PROD_RUNNER_CACHE1_INSTALL.md`](./PROD_RUNNER_CACHE1_INSTALL.md) + GitHub secrets |
| **10** | Ops | Phase C LB + DNS + WAF → [`OCI_PRE_GOLIVE_PUNCHLIST.md`](./OCI_PRE_GOLIVE_PUNCHLIST.md) |

**Detailed row-by-row:** [`OCI_PROD_APPLY_SHEET.md`](./OCI_PROD_APPLY_SHEET.md)

---

## Phases (status tracker)

Update **Status** when you finish a phase: `Not Started` | `In Progress` | `Blocked` | **Done**  
Also update **PM CSV** + **`OCI_INFRA_STATUS.md`** same day.

| Phase | Name | Primary doc | Status |
|-------|------|-------------|--------|
| **G** | **STG-GATE** + incident review | [`STG_TO_PROD_PIPELINE.md`](./STG_TO_PROD_PIPELINE.md), [`STAGING_DEPLOY_INCIDENTS.md`](./STAGING_DEPLOY_INCIDENTS.md) | ☐ |
| **0** | Account, compartment, budget, quota | Apply sheet §0 | **Partial** — prod compartment + budget **Managuruji-Budget** done; STG-GATE ☐ |
| **A** | Terraform network + buckets (+ NSG) | [`OCI_PROD_TERRAFORM.md`](./OCI_PROD_TERRAFORM.md) Phase A | **Done** ✅ `plan` **No changes** 2026-11-30 |
| **B** | Manual IAM (app + pgBackRest) | IAM docs | **Done** ✅ 2026-12-01 |
| **C** | Terraform compute + volumes | [`OCI_PROD_TERRAFORM.md`](./OCI_PROD_TERRAFORM.md) Phase C | **Done** ✅ 2026-12-01 — `plan` no changes |
| **J** | **OCI Bastion** (P1-JUMP) | [`PROD_BASTION_SETUP.md`](./PROD_BASTION_SETUP.md) | **Done** ✅ 2026-12-01 — SSH to **cache-1** via `Connect-ProdFleet.ps1`; **SSH-BASTION** on `nsg-data` |
| **G2** | cache-1 runner + SSH smoke | [`PROD_RUNNER_CACHE1_INSTALL.md`](./PROD_RUNNER_CACHE1_INSTALL.md) | **Done** ✅ 2026-12-01 — runner + deploy SSH + `production` env |

### Phase **D** sub-steps (update as you go)

| Step | Status | Evidence |
|------|--------|----------|
| **D0** Base packages + chrony (5 hosts) | **Partial** — confirm all five if not done | hostnames on each VM |
| **D1** db data volumes 100G | **Done** ✅ | `df -h /var/lib/postgresql` on db-1/db-2 |
| **D2** etcd 3-node (app-1, app-2, cache-1) | **Done** ✅ **2026-12-02** | `etcdctl endpoint health` 3/3; `member list` 3× `started` |
| **D3** Patroni + PG16 | **Done** ✅ **2026-12-03** | `patronictl list`: Leader + Replica streaming; PG **16.16** |
| **D4–D8** HAProxy, Redis, Sentinel, PgBouncer, smoke | Not started | — |

**D2 incidents:** [`PROD_BUILD_INCIDENTS.md`](./PROD_BUILD_INCIDENTS.md) #9–#14 · scripts: `prod_etcd_*`.
**D3 incidents:** [`PROD_BUILD_INCIDENTS.md`](./PROD_BUILD_INCIDENTS.md) #15–#21 · scripts: `prod_patroni_*`, `pgdg_ol9_fixup.sh` (etcd3, `/etc/patroni` perms, shared secrets).
| **D** | Data tier: etcd, Patroni, Redis Docker, Sentinel, HAProxy, PgBouncer | [`PROD_PHASE_D_STEP_BY_STEP.md`](./PROD_PHASE_D_STEP_BY_STEP.md) | **In Progress** — **D2–D3 Done** ✅; **D4+** next |
| **E** | Bootstrap + migrate **041** | Runbook §3.6, go-no-go B | ☐ |
| **F** | App tier + systemd + `api.env` | [`PROD_PHASE_F_STEP_BY_STEP.md`](./PROD_PHASE_F_STEP_BY_STEP.md) | **Next** — DB migrate ✅ |
| **H** | LB/TLS/DNS/WAF | Apply sheet §0.4, §0.6 | ☐ |
| **I** | Go-no-go + MVP checklist | [`MVP_GO_NO_GO_CHECKLIST.md`](./MVP_GO_NO_GO_CHECKLIST.md) | ☐ |

---

## What we track (SSOT map)

| Artifact | Tracks |
|----------|--------|
| **This file** | Phase status + where to start |
| [`OCI_INFRA_STATUS.md`](./OCI_INFRA_STATUS.md) | Terraform/staging/prod **facts** (IPs, dates, blockers) |
| [`OCI_PROD_APPLY_SHEET.md`](./OCI_PROD_APPLY_SHEET.md) | Step-by-step **Done ☐** |
| [`OCI_PRE_GOLIVE_PUNCHLIST.md`](./OCI_PRE_GOLIVE_PUNCHLIST.md) | P0/P1 **evidence** |
| [`Mana_Guruji_OCI_PM_Tracker_Production.csv`](./project_pm/Mana_Guruji_OCI_PM_Tracker_Production.csv) | PM dates / owners |
| [`PROD_BUILD_INCIDENTS.md`](./PROD_BUILD_INCIDENTS.md) | **Bugs & surprises during prod build** |
| [`STAGING_DEPLOY_INCIDENTS.md`](./STAGING_DEPLOY_INCIDENTS.md) | Feed-forward — don’t repeat |
| Git | `feature/*` branches, PRs to `dev`; infra commits with phase notes |

**“Automatic” bugs:** GitHub **does not** auto-capture OCI console errors. Rule: **every apply failure or surprise → new row in `PROD_BUILD_INCIDENTS.md` within 24h** (symptom, cause, fix). Link PR if fixed in repo.

---

## Logging (every host — keep evidence)

| Location | What to capture |
|----------|-----------------|
| **Laptop** | `terraform plan` / `apply` output → save `production/terraform-apply-YYYYMMDD.log` (local; optional attach to incident row) |
| **cache-1** | `/var/log/mana-guruji-redis-bootstrap.log`, Actions runner `actions-runner/_diag`, `verify_prod_runner_connectivity.sh` output |
| **db-*** | Patroni log, `pgbackrest` command output → incident **P1-RESTORE** row |
| **app-*** | `journalctl -u mana-guruji-api`, celery units, beat — screenshot or log excerpt for go-no-go |
| **GitHub** | Save **deploy-prod** workflow run URL per release |
| **Ops diary** | Punch-list **Evidence** column or `PROD_BUILD_INCIDENTS.md` |

**Template command (any host):**

```bash
TS=$(date -u +%Y%m%dT%H%MZ)
sudo journalctl -u mana-guruji-api --since "1 hour ago" > "/tmp/ops-${HOSTNAME}-${TS}.log" 2>&1
```

---

## Sync rule (do it perfectly)

When **any** phase completes or **anything** breaks:

1. **Incident?** → Add row to [`PROD_BUILD_INCIDENTS.md`](./PROD_BUILD_INCIDENTS.md)  
2. **Step done?** → `OCI_PROD_APPLY_SHEET` ☐→☑ + PM CSV **Completed_Date**  
3. **Fact changed?** → `OCI_INFRA_STATUS.md` inventory  
4. **P0 gate?** → `OCI_PRE_GOLIVE_PUNCHLIST` evidence  
5. **Code fix?** → `feature/...` branch → PR (never direct `dev`/`main`)

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Initial implementation tracker + logging discipline |
| 2026-12-01 | Phase **J** Bastion SSH working; **G2** started |
| 2026-12-01 | **G2** complete; **Phase D** layman doc; D in progress |
| 2026-12-02 | **D2 etcd** complete (3/3); incidents #9–#13 logged; PM row **PRD-D2-001** |