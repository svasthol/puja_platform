# Production deploy pipeline (GitHub Actions)

**Purpose:** Production-grade, **componentized** deploys with one **orchestrated `full`** path — mirroring [`deploy-staging.yml`](../../.github/workflows/deploy-staging.yml) discipline.

**Scripts:** [`scripts/linux/remote_production_deploy.sh`](../../scripts/linux/remote_production_deploy.sh) · [`scripts/linux/prod_fleet_exec.sh`](../../scripts/linux/prod_fleet_exec.sh) · [`scripts/linux/prod_ssh_health.sh`](../../scripts/linux/prod_ssh_health.sh)  
**Workflows:** [`.github/workflows/deploy-prod.yml`](../../.github/workflows/deploy-prod.yml) · [`.github/workflows/deploy-prod-flutter.yml`](../../.github/workflows/deploy-prod-flutter.yml)  
**Networking:** NSG **SSH-DEP** / **HAPXY-D** — [`OCI_PROD_NSG_MATRIX.md`](./OCI_PROD_NSG_MATRIX.md)  
**etcd / Patroni:** [`OCI_ETCD_PATRONI.md`](./OCI_ETCD_PATRONI.md)

**Prereqs:** [`OCI_PRE_GOLIVE_PUNCHLIST.md`](./OCI_PRE_GOLIVE_PUNCHLIST.md) **P0-CI** — self-hosted runner on **`cache-1`** (orchestrator), labels `self-hosted`, `Linux`, `ARM64`, `production`.  
**Install runbook:** [`PROD_RUNNER_CACHE1_INSTALL.md`](./PROD_RUNNER_CACHE1_INSTALL.md) · smoke: [`scripts/linux/verify_prod_runner_connectivity.sh`](../../scripts/linux/verify_prod_runner_connectivity.sh)

---

## Why runner on **cache-1** (not app-1)

| Reason | Detail |
|--------|--------|
| **Load isolation** | app-1 runs API, admin, Celery, beat, HAProxy, PgBouncer, etcd, Sentinel — deploy **pip/npm/systemctl** spikes belong off that box |
| **RAM budget** | cache-1 **6 GB** — runner idle is small; **npm builds run on app nodes via SSH**, not on cache |
| **Security** | Runner needs **outbound HTTPS** to GitHub (NAT), not inbound from GitHub |
| **Migrate** | Single `migrate.sh` from cache using `DATABASE_ADMIN_URL` → app HAProxy **:5000** (NSG **HAPXY-D**) |

**Trade-off:** cache-1 also runs Redis, etcd, Sentinel — keep **org runner concurrency = 1** and avoid large parallel jobs.

---

## Component matrix

| Component | Workflow input | Executes on | Work happens on |
|-----------|----------------|-------------|------------------|
| **Repo preflight** | `preflight_only` | GitHub **hosted** | Scripts only |
| **DB preflight live** | `full` / migrate / bootstrap | **cache-1 runner** | `deploy_preflight_live.py` |
| **DB provision** | `db_provision_only` | **cache-1 runner** | `bootstrap_python_runtime.sh` (pip) → `prod_ensure_database.sh` |
| **DB bootstrap** | `db_bootstrap_only` | **cache-1 runner** | `bootstrap_python_runtime.sh` (pip) → `bootstrap.sh` (Vault `DATABASE_ADMIN_URL`) |
| **DB migrate** | `db_migrate_only` / `full` (DB leg) | **cache-1 runner** | `bootstrap_python_runtime.sh` (pip) → `migrate.sh` → **041** |
| **Backend API** | `backend_only` / `full` | cache-1 orchestrates | **SSH → app-2 then app-1** |
| **Celery** | `celery_only` / `full` | cache-1 orchestrates | SSH both apps; **beat app-1 only** |
| **Admin UI** | `admin_only` / `full` | cache-1 orchestrates | SSH **npm ci/build** on app nodes |
| **Systemd install** | `install_systemd` | cache-1 orchestrates | SSH fleet |
| **Flutter** | Separate workflow | Hosted + dispatch | PujaPlatformFlutter repo |

**Rule:** **One migrate writer** per release — never `migrate.sh` on both app nodes.

---

## Job order (`full`)

```text
preflight-repo (hosted)
    → preflight-live (cache-1 runner)
    → db-migrate (cache-1 — **Vault** → HAProxy :5000)
    → backend-api (PROD_FLEET_ORCHESTRATOR=1 → SSH fleet)
    → celery-workers
    → admin-ui
    → deploy-summary
```

---

## GitHub configuration

### Where to set variables (important)

Job `if:` conditions read **`vars.PROD_*`** from **repository** variables. Values added only under **Environments → production** may **not** enable jobs 2–6 (summary then shows `PROD_DEPLOY_ENABLED is not true` and `db-migrate` is **skipped**).

**Set these on the Repository tab (required):**

1. Open [puja_platform → Settings → Secrets and variables → Actions → Variables](https://github.com/svasthol/puja_platform/settings/variables/actions)
2. Ensure the **Repository** tab is selected (not **Environment**).
3. **New repository variable** for each row below (`true` is lowercase text).

You may duplicate the same names under **Environments → production** for documentation; **repository** copies are what gate the workflow.

### Repository variables

| Variable | Example | Purpose |
|----------|---------|---------|
| `PROD_DEPLOY_ENABLED` | `true` | Master switch jobs 2–6 |
| `PROD_PREFLIGHT_LIVE_ENABLED` | `true` | Live DB preflight on runner |
| `PROD_REPO_DIR` | `/opt/mana-guruji/src/puja_platform` | Clone on **cache-1** (+ app nodes) |
| `PROD_VENV_DIR` | `/opt/mana-guruji/venv` | Python venv on cache (migrate) + apps |
| `PROD_RUNNER_LABELS` | `["self-hosted","Linux","ARM64","production"]` | `runs-on` JSON |

### Environment **`production`** (GitHub)

| Item | Purpose |
|------|---------|
| **Optional approval gate** | Keep `environment: production` for manual approval only — **no** fleet `DATABASE_*` or `PROD_APP*_SSH` in GitHub after Vault CI merge |
| **Orchestrator env SSOT** | OCI Vault secret `prod-orchestrator-env` on **cache-1** via instance principal — see [`PROD_VAULT_DEPLOY_OPS_LAYMAN.md`](./PROD_VAULT_DEPLOY_OPS_LAYMAN.md) |
| **Pointer file** | `/etc/mana-guruji/vault-deploy.conf` from [`deploy/env/production.vault-pointer.env.example`](../../deploy/env/production.vault-pointer.env.example) |

**First-time DB order (manual components):** `db_provision_only` → `db_bootstrap_only` → `db_migrate_only` → **Phase F** app `api.env` + fleet deploy — [`PROD_PHASE_F_STEP_BY_STEP.md`](./PROD_PHASE_F_STEP_BY_STEP.md).

### Dev laptop vs staging vs prod

| Surface | Orchestrator / DB URLs | App config |
|---------|------------------------|------------|
| **Dev laptop** | Local `.env` / `api.env` — **never** OCI Vault or prod URLs | Your machine |
| **Staging** | GitHub `STAGING_*` + `/etc/mana-guruji/api.env` on stg VM — **no Vault** | [`STAGING_DEPLOY_PIPELINE.md`](./STAGING_DEPLOY_PIPELINE.md) |
| **Production CI** | Vault on cache-1 only (`prod_runner_entrypoint.sh`) | `/etc/mana-guruji/api.env` on **app nodes** (Phase F) |

### Self-hosted runner pitfalls (fixed in repo)

| Symptom | Cause | Fix |
|---------|--------|-----|
| `setup-python` **3.12 arm64 not found** on cache-1 | `actions/setup-python` is for GitHub-hosted runners only | Jobs 2–6 use **`PROD_VENV_DIR`** + `bootstrap_python_runtime.sh` — enforced in `deploy_preflight_repo.py` |
| Same **setup-python** error after merging a fix | **Re-run failed jobs** keeps workflow YAML at the **original run commit** | **Run workflow** again on **`main`** (do not Re-run). Inline guard fails `run_attempt > 1` |
| `Can't find action.yml` under `.github/actions/...` | Local composite actions need **checkout**; prod jobs use **`PROD_REPO_DIR`** only | Use **inline `run:`** steps on self-hosted prod jobs (no `./.github/actions/` without checkout) |
| `mktemp ... /run/... Permission denied` | Runner user cannot write `/run` | `TMPDIR=/tmp` in workflow; Vault loader uses `/tmp` |
| `remote_production_deploy.sh: Permission denied` (exit **126**) | `git reset --hard` drops `+x` on `.sh` | `prod_runner_entrypoint.sh` chmods after sync and runs deploy via **`bash script.sh`**; workflow invokes **`bash prod_runner_entrypoint.sh`** |

### Runner host (**cache-1**)

1. **OCI Bastion** → SSH to cache-1; install Actions runner (`Linux` / `ARM64`).
2. **Outbound NAT** — verify `curl -fsS https://github.com`.
3. **Clone + venv on cache** (migrate + orchestration only): same paths as `PROD_REPO_DIR` / `PROD_VENV_DIR`.
4. **SSH key** on cache (deploy user `opc`): `PROD_APP1_SSH` / `PROD_APP2_SSH` **passwordless** to both apps (`data_ssh_app` NSG).
5. **sudo** for `systemctl` on **app nodes** via SSH (remote script), not on cache for API units.
6. GitHub **Settings → Actions → Runners**: **Maximum concurrent jobs = 1** for this runner group.

### Legacy (not recommended)

Runner on **app-1** with `PROD_FLEET_ORCHESTRATOR=0` + `PROD_PEER_SSH` still works in `prod_fleet_exec.sh` for rollback/testing.

---

## Production safety

| Rule | Implementation |
|------|----------------|
| **Orchestrator** | `PROD_FLEET_ORCHESTRATOR=1` + `prod_runner_entrypoint.sh` (sync `GIT_REF` → Vault → command); no API/Celery restart on cache |
| **Migrate URL** | **OCI Vault** `prod-orchestrator-env` on cache-1; `migrate.sh` accepts `DATABASE_URL` / `DATABASE_MIGRATE_URL` / `DATABASE_ADMIN_URL` |
| **First-time DB** | Manual components: `db_provision_only` → `db_bootstrap_only` → `db_migrate_only` — **`full` does not run provision/bootstrap** |
| **Preflight live** | Vault must include **`DATABASE_URL`** (app/pg_roles gate) for `full` / `db_migrate_only` |
| **Rolling** | app-2 **before** app-1; beat only on app-1 SSH leg |
| **Health** | `prod_ssh_health.sh` curls app-1 `:8000/health/live` via SSH |
| **Post-migrate** | `check_tds_readiness.py --strict` |
| **Peer optional** | Workflow `skip_peer` → only `PROD_APP1_SSH` |
| **Master switch** | `PROD_DEPLOY_ENABLED=true` |

---

## Related

| Doc | Role |
|-----|------|
| [`PROD_VAULT_DEPLOY_OPS_LAYMAN.md`](./PROD_VAULT_DEPLOY_OPS_LAYMAN.md) | OCI Vault **`prod-orchestrator-env`**, IAM, pin-to-pin tests (no GitHub fleet secrets) |
| [`OCI_ETCD_PATRONI.md`](./OCI_ETCD_PATRONI.md) | Why etcd + ports |
| [`OCI_PROD_NSG_MATRIX.md`](./OCI_PROD_NSG_MATRIX.md) | NSG sign-off |
| [`OCI_OBJECT_STORAGE_IAM.md`](./OCI_OBJECT_STORAGE_IAM.md) | **Manual** IAM for buckets |
| [`STAGING_DEPLOY_PIPELINE.md`](./STAGING_DEPLOY_PIPELINE.md) | Staging analogue |

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Runner moved to **cache-1** orchestrator; SSH fleet; migrate via secrets; NSG matrix |
| 2026-11-30 | Initial prod component pipeline |