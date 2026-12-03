# GitHub Actions runner on **cache-1** — install + fleet connectivity

**Layman step-by-step:** [`PROD_G2_STEP_BY_STEP.md`](./PROD_G2_STEP_BY_STEP.md) — start here if you want click-by-click instructions.

**Role:** Single **orchestrator** for [`deploy-prod.yml`](../../.github/workflows/deploy-prod.yml).  
**Does not replace:** first-time **Patroni / Redis / etcd / HAProxy** install (Ansible or [`OCI_PROD_MANUAL_RUNBOOK.md`](./OCI_PROD_MANUAL_RUNBOOK.md)).  
**NSG SSOT:** [`OCI_PROD_NSG_MATRIX.md`](./OCI_PROD_NSG_MATRIX.md) — rows **SSH-DEP**, **HAPXY-D**.

---

## Architecture (load normalized)

```text
                    GitHub Actions
                           │
              outbound HTTPS (443) via NAT
                           │
                    ┌──────▼──────┐
                    │  cache-1    │  github_actions_runner
                    │  (private)  │  git + venv (migrate/preflight only)
                    └──────┬──────┘
                           │
         ┌─────────────────┼─────────────────┐
         │ SSH :22         │ TCP :5000       │ TCP (preflight DB URL)
         ▼                 ▼                 ▼
    app-1 / app-2      HAProxy (app-1)    PgBouncer / HA :5000
    deploy target      migrate path       (secrets DATABASE_*)

    db-1 / db-2  ◄── no SSH from routine CD ── Patroni only via :5000 / HA stack
    cache-1      ◄── runner lives here; do not restart Redis/etcd during deploy jobs
```

**Principle:** Routine release deploy touches **app tier over SSH**. **Database schema** changes go through **HAProxy :5000** from cache (one writer). **Data tier VMs** are not git-pulled on every release.

---

## Connectivity matrix (cache-1 → fleet)

Required for **P0-CI** before enabling `PROD_DEPLOY_ENABLED`.

| From | To | Port / proto | Purpose | NSG row | Verified by |
|------|-----|--------------|---------|---------|-------------|
| cache-1 | **app-1** | **22/TCP** | SSH deploy, beat host | SSH-DEP | `ssh opc@app-1` |
| cache-1 | **app-2** | **22/TCP** | SSH rolling deploy | SSH-DEP | `ssh opc@app-2` |
| cache-1 | **app-1** (or VIP) | **5000/TCP** | `migrate.sh`, bootstrap SQL | HAPXY-D | `nc -zv <app-1> 5000` |
| cache-1 | **app-1** | **6432/TCP** *optional* | Preflight via PgBouncer if `DATABASE_URL` uses it | app ingress from data *if used* | `psql` / preflight script |
| cache-1 | Internet | **443/TCP** | GitHub runner + `git fetch` | NAT egress | `curl -fsS https://github.com` |
| cache-1 | **—** | — | **No SSH to db-1/db-2** in CD workflow | — | By design |

Apps (via SSH) still need their existing paths to **cache-1:6379** (Redis), **etcd**, etc. — those are **app → data** rules, not runner rules.

---

## Install checklist (Bastion → cache-1)

Do after **Terraform phase B** (cache-1 VM up, private IP in inventory).

### 1. Bastion access

- OCI **Bastion** session → `ssh opc@<cache-1-private-ip>` (**P1-JUMP**).
- Prefer **no** public IP on cache-1.

### 2. Base layout (cache only — not app runtime)

```bash
sudo mkdir -p /opt/mana-guruji/src /opt/mana-guruji/actions-runner
sudo chown -R opc:opc /opt/mana-guruji

# OL9: git, python 3.12 venv for migrate/preflight
sudo dnf install -y git python3.12 python3.12-devel
python3.12 -m venv /opt/mana-guruji/venv
```

Clone (once):

```bash
git clone <your-repo-url> /opt/mana-guruji/src/puja_platform
cd /opt/mana-guruji/src/puja_platform
git checkout main
```

**Do not** install `mana-guruji-api` systemd units on cache unless you explicitly want local smoke (not required).

### 3. GitHub Actions runner

Repo → **Settings → Actions → Runners → New self-hosted runner** → **Linux**, **ARM64**.

On cache-1:

```bash
cd /opt/mana-guruji/actions-runner
# paste download + config commands from GitHub UI
./config.sh --url https://github.com/<org>/<repo> --token <TOKEN> \
  --labels self-hosted,Linux,ARM64,production \
  --name cache-1-prod --work _work --replace

sudo ./svc.sh install opc
sudo ./svc.sh start
```

GitHub org setting: **max concurrent jobs = 1** for this runner (or runner group).

### 4. SSH deploy key (cache → app fleet)

On **cache-1** as `opc`:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_prod_deploy -N ""
cat ~/.ssh/id_ed25519_prod_deploy.pub
```

On **app-1** and **app-2**, the public key must be in `opc`’s `authorized_keys`. **Easiest:** append the **same `.pub` line** to Terraform `ssh_public_key` (keep your laptop key on line 1) and `terraform apply` (updates all 5 VMs — no manual login to app):

```hcl
# terraform.tfvars — two lines in one string (OCI metadata)
ssh_public_key = <<-EOKEY
ssh-ed25519 AAAA... your-laptop-key
ssh-ed25519 AAAA... paste id_ed25519_prod_deploy.pub here
EOKEY
```

**You cannot** open a Bastion session straight to **app-private** with the current bastion (target subnet = data-private). Use **cache-1** first; do **not** point Bastion at `10.50.1.167` on the same cache-only session — you will land on **cache-1** again.

Test:

```bash
ssh -o BatchMode=yes -i ~/.ssh/id_ed25519_prod_deploy opc@<app-1-private-ip> hostname
ssh -o BatchMode=yes -i ~/.ssh/id_ed25519_prod_deploy opc@<app-2-private-ip> hostname
```

Configure default on cache (optional):

```bash
cat >>~/.ssh/config <<'EOF'
Host app-1-prod
  HostName <app-1-private-ip>
  User opc
  IdentityFile ~/.ssh/id_ed25519_prod_deploy
Host app-2-prod
  HostName <app-2-private-ip>
  User opc
  IdentityFile ~/.ssh/id_ed25519_prod_deploy
EOF
```

App nodes need **passwordless sudo** for `systemctl restart` on deploy user (same as staging discipline).

### 5. App nodes — git clone parity

**app-1** and **app-2** each need:

- `/opt/mana-guruji/src/puja_platform` (git)
- `/opt/mana-guruji/venv` (Python bootstrap via deploy script)
- `/etc/mana-guruji/api.env` (runtime — not on cache)

First deploy or Ansible lays these down; runner only **syncs git + venv + restart** over SSH.

### 6. GitHub **production** environment

**Secrets** (required):

| Secret | Example value |
|--------|----------------|
| `PROD_APP1_SSH` | `opc@10.50.1.167` |
| `PROD_APP2_SSH` | `opc@10.50.1.207` |
| `DATABASE_ADMIN_URL` | `postgresql://puja_migrate:***@10.50.2.10:5000/Mana_Guruji` |
| `DATABASE_URL` | Reachable from cache (e.g. same host :5000 admin read, or app :6432 if policy allows) |

**Variables:**

| Variable | Value |
|----------|--------|
| `PROD_DEPLOY_ENABLED` | `false` until smoke passes, then `true` |
| `PROD_PREFLIGHT_LIVE_ENABLED` | `false` until migrate smoke, then `true` |
| `PROD_REPO_DIR` | `/opt/mana-guruji/src/puja_platform` |
| `PROD_VENV_DIR` | `/opt/mana-guruji/venv` |

### 7. Connectivity smoke (on cache-1)

From repo on cache:

```bash
cd /opt/mana-guruji/src/puja_platform
chmod +x scripts/linux/verify_prod_runner_connectivity.sh
export PROD_APP1_SSH=opc@<app-1-ip>
export PROD_APP2_SSH=opc@<app-2-ip>
export PROD_HAPROXY_HOST=<app-1-ip>
./scripts/linux/verify_prod_runner_connectivity.sh
```

### 8. Workflow smoke (GitHub UI)

1. `workflow_dispatch` → **preflight_only** → green.  
2. `PROD_DEPLOY_ENABLED=false` → confirm no fleet jobs.  
3. Enable migrate path: one **`db_migrate_only`** on empty/staging clone DB (after HA stack up).  
4. **`backend_only`** with rolling → `prod_ssh_health` green.  
5. Set `PROD_DEPLOY_ENABLED=true`.

**P0-CI evidence:** screenshot runner online + connectivity script log + one successful `db_migrate_only` or `backend_only`.

---

## What “deploy all components” means in CD

| Fleet host | Routine `deploy-prod.yml` | How updated |
|------------|---------------------------|-------------|
| **app-1** | Yes | SSH: git, pip, API, Celery, **beat**, admin |
| **app-2** | Yes | SSH: git, pip, API, Celery, admin |
| **cache-1** | Runner host only | git/venv on cache for **migrate** job; **no** API/Celery units |
| **db-1, db-2** | Indirect | **SQL migrate** via HAProxy :5000 only |
| **cache-1** Redis/etcd | No | Ansible / runbook; avoid restarts during Actions jobs |

**Full stack provisioning** (all five boxes) remains **Terraform + Ansible/runbook**, not this runner.

---

## Operations

| Task | Action |
|------|--------|
| Runner upgrade | GitHub UI config token; `./config.sh` on cache |
| Rotate deploy SSH key | New key on cache; update `authorized_keys` on apps |
| Stuck job | GitHub → cancel; `sudo systemctl restart actions.runner.*` on cache |
| Redis/etcd load | Do not run `full` deploy during Patroni failover drill |

---

## Related

| Doc | Role |
|-----|------|
| [`PROD_DEPLOY_PIPELINE.md`](./PROD_DEPLOY_PIPELINE.md) | Workflow matrix |
| [`deploy-prod.yml`](../../.github/workflows/deploy-prod.yml) | Job definitions |
| [`OCI_OBJECT_STORAGE_IAM.md`](./OCI_OBJECT_STORAGE_IAM.md) | Manual IAM (not via runner) |

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Initial cache-1 runner install + connectivity matrix |