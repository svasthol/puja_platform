# Production deploy secrets — OCI Vault ops guide (cache-1 / CI)

**Who this is for:** operators setting up or changing **GitHub-runner deploy secrets** on prod without using GitHub Environment secrets or `deploy.env` on disk long-term.

**Policy (Mana Guruji prod):**

| Store in OCI Vault | Store on VMs only (not Vault) |
|------------------|-------------------------------|
| What **`deploy-prod.yml` used to inject** from GitHub: SSH targets, `DATABASE_*` for migrate/bootstrap on **cache-1** | **`/etc/mana-guruji/api.env`** on app-1 & app-2 (same idea as staging) |
| One secret bundle: **`prod-orchestrator-env`** | **`/etc/mana-guruji/admin.env`** on apps when admin is deployed |

**Related:** [`PROD_DEPLOY_PIPELINE.md`](./PROD_DEPLOY_PIPELINE.md) · [`PROD_RUNNER_CACHE1_INSTALL.md`](./PROD_RUNNER_CACHE1_INSTALL.md) · [OCI: Creating a secret](https://docs.oracle.com/en-us/iaas/Content/secret-management/Tasks/create-secret.htm)

---

## Current prod facts (Hyderabad)

| Item | Value |
|------|--------|
| Region | **India South (Hyderabad)** `ap-hyderabad-1` |
| Compartment | **`mana-guruji-production`** |
| Vault name | **`mana-guruji-prd-deployment-vault`** (virtual vault — **not** virtual private) |
| Master key | Software **AES** symmetric (e.g. `mana-guruji-prd-deployment-master`) |
| Deploy secret name | **`prod-orchestrator-env`** |
| Runner host | **cache-1** `10.50.2.144` — self-hosted GitHub Actions |
| DB path for CI | HAProxy on **app-1** `10.50.1.167` **port 5000** (never PgBouncer `:6432` for migrate) |

**Checklist — you are done with setup when all are true:**

- [x] Vault **Active**
- [x] Secret **`prod-orchestrator-env`** with **Current** version
- [x] Dynamic group **`mana-guruji-prod-cache-1`** matches **cache-1 instance OCID**
- [x] IAM policy allows **read secret-family** + **use keys** in prod compartment
- [x] `oci secrets secret-bundle get … --auth instance_principal` on cache-1 succeeds
- [ ] Repo workflow loads Vault (no GitHub `DATABASE_*` / `PROD_APP*_SSH`) — track in git
- [ ] CI: provision → bootstrap → migrate

---

## The idea in one picture

```text
  GitHub (workflow_dispatch only — no fleet secrets)
           │
           │  HTTPS outbound (NAT)
           v
  cache-1  runner job
           │
           │  instance principal (IMDS 169.254.169.254 + IAM)
           v
  OCI Vault  prod-orchestrator-env
           │
           │  export PROD_APP*_SSH, DATABASE_* …
           v
  SSH ──> app-1 / app-2          migrate.sh ──> app-1:5000 ──> Patroni primary

  Bastion = laptop ──> cache-1 only (humans).  CI never uses Bastion.

  api.env on apps = files on disk (Phase F), NOT this Vault secret.
```

| Word | Plain meaning |
|------|----------------|
| **IMDS** | In-VM metadata HTTP API (`169.254.169.254`) — proves **which instance** this is |
| **Instance principal** | OCI auth: “this VM may call APIs allowed by its dynamic group” |
| **Secret version** | Each paste/update of secret text; **Current** = what CI should read |
| **Oracle Cloud Agent** | Separate daemon (Bastion plugin, monitoring); **not** the Vault client |

**Note:** `127.0.0.1:2019` metadata may be **refused** on some images; **`169.254.169.254`** and **`oci --auth instance_principal`** still work.

---

## Secret contents: `prod-orchestrator-env`

Multiline **dotenv** (manual generation in Console). **Never** commit real values to git.

### Always include (fleet + CI paths)

```env
PROD_APP1_SSH=opc@10.50.1.167
PROD_APP2_SSH=opc@10.50.1.207
PROD_HAPROXY_HOST=10.50.1.167
PROD_FLEET_ORCHESTRATOR=1
PROD_ROLLING_PEER_FIRST=1
REPO_ROOT=/opt/mana-guruji/src/puja_platform
VENV_DIR=/opt/mana-guruji/venv
```

### Database URLs (all via `10.50.1.167:5000`)

**Common mistake:** `postgresql://postgres:pass@postgres:5432/postgres` — here the **host** is the Docker name `postgres`. Prod must use the **app-1 private IP** and **port 5000** (HAProxy), with database name `postgres` or `Mana_Guruji` in the path:

```text
DATABASE_SUPERUSER_URL=postgresql://postgres:URL_ENCODED_PASSWORD@10.50.1.167:5000/postgres
```

(`postgres` before `@` = **username**; after `@` = **host:port**, not the word `postgres`.)

| Variable | When needed | Role / DB |
|----------|-------------|-----------|
| `DATABASE_SUPERUSER_URL` | **db_provision** (create DB + extensions) | `postgres` → database **`postgres`** |
| `DATABASE_ADMIN_URL` | **db_bootstrap**, grants | `postgres` → **`Mana_Guruji`** |
| `DATABASE_MIGRATE_URL` | **db_migrate** (after bootstrap) | `puja_migrate` → **`Mana_Guruji`** |
| `DATABASE_URL` | **preflight-live** (after bootstrap) | `puja_app` → **`Mana_Guruji`** |

**Do not put in this Vault secret:** `SECRET_KEY`, Razorpay, Setu, Redis — those belong in **`/etc/mana-guruji/api.env`** on app nodes (Phase F). **`migrate.sh` / Alembic** on cache-1 only need the `DATABASE_*` lines above.

**Bootstrap default passwords:** first `bootstrap.sh` creates `puja_migrate` / `puja_app` with password **`dev_password`** ([`bootstrap_puja_*_role.sql`](../../scripts/bootstrap_puja_migrate_role.sql)). You may add migrate/app URLs with `dev_password` **after** bootstrap, then **rotate** and create a **new secret version**.

**URL encoding:** if postgres password contains `/`, `@`, `#`, `%`, encode in the **password segment only** (`/` → `%2F`, `@` → `%40`). Otherwise clients parse the URL wrong.

**Phased Vault content:**

1. **Version 1 (before DB exists):** fleet vars + `DATABASE_SUPERUSER_URL` + `DATABASE_ADMIN_URL` only.
2. **Version 2 (after bootstrap):** add `DATABASE_MIGRATE_URL` + `DATABASE_URL` (`dev_password` or rotated).
3. **Version 3+:** after `ALTER ROLE` / Patroni rotation — update all affected URLs.

---

## Part A — Create vault & key (one-time)

Console: **☰ → Identity & Security → Vault** (Key Management).

| Step | Action |
|------|--------|
| A1 | Compartment: **`mana-guruji-production`** |
| A2 | **Create vault** → name **`mana-guruji-prd-deployment-vault`** → **do not** enable virtual private vault |
| A3 | Wait **State = Active** |
| A4 | Open vault → **Master encryption keys → Create key** |
| A5 | Protection: **Software**, Algorithm: **AES**, name e.g. **`mana-guruji-prd-deployment-master`** |
| A6 | **Create key** → **Enabled** |

---

## Part B — Create secret (first time)

Console: **☰ → Identity & Security → Secret Management** (or banner from Vault page).

| Step | Action |
|------|--------|
| B1 | **Create secret** |
| B2 | Compartment: **`mana-guruji-production`** |
| B3 | Name: **`prod-orchestrator-env`** |
| B4 | Description: `Mana Guruji prod deploy orchestrator (cache-1)` |
| B5 | Vault: **`mana-guruji-prd-deployment-vault`** |
| B6 | Encryption key: your **AES software** master key |
| B7 | Generation: **Manual** |
| B8 | Secret contents: paste dotenv (section above); replace placeholders on a secure workstation |
| B9 | Cross-region replication: **Off** |
| B10 | Auto-rotation: **Off** (no ADB/Function target required) |
| B11 | **Create secret** |

Record **Secret OCID** from secret details (needed for CLI tests). Example shape: `ocid1.vaultsecret.oc1.ap-hyderabad-1.…`

---

## Part C — IAM (cache-1 reads secrets)

### C1 — Instance OCID (must match dynamic group exactly)

On **cache-1**:

```bash
curl -sS http://169.254.169.254/opc/v1/instance/ | grep -o '"id"[[:space:]]*:[[:space:]]*"[^"]*"'
```

Copy the OCID inside quotes.

### C2 — Dynamic group

**Identity & Security → Dynamic groups → Create**

| Field | Value |
|-------|--------|
| Name | `mana-guruji-prod-cache-1` |
| Matching rule | `instance.id = '<paste-cache-1-ocid>'` |

### C3 — Policy

**Identity & Security → Policies → Create** (compartment **`mana-guruji-production`**, or tenancy per your IAM practice)

| Field | Example |
|-------|---------|
| Name | `Managuruji-gitrunner-vaultacces-policy` |
| Statements | See below |

```text
Allow dynamic-group mana-guruji-prod-cache-1 to read secret-family in compartment mana-guruji-production
Allow dynamic-group mana-guruji-prod-cache-1 to use keys in compartment mana-guruji-production
```

Wait **2–5 minutes** after create/edit.

---

## Part D — Install OCI CLI on cache-1 (one-time)

```bash
sudo dnf install -y python3.12 python3.12-pip
/opt/mana-guruji/venv/bin/pip install --upgrade pip oci-cli
sudo ln -sf /opt/mana-guruji/venv/bin/oci /usr/local/bin/oci
oci --version
```

---

## Part E — Pin-to-pin tests (run on cache-1)

Replace `SECRET_OCID` with your **real** OCID from Console (secret details → **Copy OCID**).  
**Do not** type the literal text `SECRET_OCID` — that is only a placeholder in this doc.

**Find OCID from CLI (cache-1):**

```bash
COMPARTMENT_OCID='ocid1.compartment.oc1..aaaaaaaaxwhg7s53pft6uq5rdtdwl5hvk7te5b7rcesf3fylrviliszvchsa'
oci vault secret list --compartment-id "$COMPARTMENT_OCID" --auth instance_principal \
  --all --query "data[?\"secret-name\"=='prod-orchestrator-env'].id | [0]" --raw-output
```

### E1 — Metadata (human check)

```bash
curl -sS --connect-timeout 3 http://169.254.169.254/opc/v1/instance/ | head -5
```

**Pass:** JSON with `compartmentId`, `displayName` / `hostname` for cache-1.

### E2 — Instance principal (IAM + IMDS)

CLI 3.x has no `oci iam region get`. Use **region list** (read-only, needs broad IAM read) or skip to **E4** if you already read the secret successfully.

```bash
oci iam region list --auth instance_principal --query 'data[?name==`ap-hyderabad-1`]' --output table
```

**Pass:** a row for **ap-hyderabad-1**.

**Alternate (if E4 passes, E2 is optional):** instance principal is already proven.

**Fail:** fix dynamic group OCID (C1) or policy (Part C).

### E3 — List secrets (optional)

```bash
COMPARTMENT_OCID='ocid1.compartment.oc1..aaaaaaaaxwhg7s53pft6uq5rdtdwl5hvk7te5b7rcesf3fylrviliszvchsa'
oci vault secret list --compartment-id "$COMPARTMENT_OCID" --auth instance_principal \
  --query 'data[*].{"name":"secret-name"}' --output table
```

**Pass:** table includes **`prod-orchestrator-env`**.

### E4 — Read Current bundle (masked)

```bash
# Paste the OCID from Console or from the "Find OCID" command above — not the word SECRET_OCID
SECRET_OCID='ocid1.vaultsecret.oc1.ap-hyderabad-1.amaaaaaa...your-full-ocid...'
oci secrets secret-bundle get \
  --secret-id "$SECRET_OCID" \
  --stage CURRENT \
  --auth instance_principal \
  --query 'data."secret-bundle-content".content' --raw-output | base64 -d \
  | grep -E '^PROD_|^REPO_|^VENV_|^DATABASE_' \
  | sed 's/=.*$/=***/'
```

**Pass:** lines like `PROD_APP1_SSH=***`, `DATABASE_ADMIN_URL=***` (no values in logs).

### E5 — SSH + HAProxy (orchestrator network, not Vault)

```bash
export PROD_APP1_SSH=opc@10.50.1.167 PROD_APP2_SSH=opc@10.50.1.207
ssh -o BatchMode=yes "$PROD_APP1_SSH" hostname
ssh -o BatchMode=yes "$PROD_APP2_SSH" hostname
nc -z -w 3 10.50.1.167 5000 && echo HAProxy_5000_OK
```

**Pass:** `app-1`, `app-2`, `HAProxy_5000_OK`.

### E6 — Decode to temp file for script dry-run (optional, sensitive)

Only on cache-1; delete immediately after test.

```bash
RUN=$(mktemp /run/mana-guruji-orchestrator.XXXXXX.env)
chmod 600 "$RUN"
oci secrets secret-bundle get --secret-id "$SECRET_OCID" --stage CURRENT \
  --auth instance_principal \
  --query 'data."secret-bundle-content".content' --raw-output | base64 -d >"$RUN"
wc -l "$RUN"
# source via emit helper when wired in repo:
# set -a && eval "$(python3 /opt/mana-guruji/src/puja_platform/scripts/linux/emit_api_env_exports.py "$RUN")" && set +a
rm -f "$RUN"
```

---

## Part F — Add or change secret values (new version)

**Do not** edit secrets in git. **Create secret version** in Console.

| Step | Action |
|------|--------|
| F1 | **Secret Management** → click **`prod-orchestrator-env`** |
| F2 | **Create secret version** |
| F3 | **Manual** → paste **full** dotenv (all keys you need — versions replace the active bundle, not merge) |
| F4 | Stage **CURRENT** (default) |
| F5 | **Create** |
| F6 | On cache-1 re-run **E4** (masked) to confirm new keys present |
| F7 | Re-run failed CI job (no GitHub secret change) |

**When to add keys:**

| Event | Add/update in new version |
|-------|---------------------------|
| After `Mana_Guruji` provision | `DATABASE_ADMIN_URL` (if not already) |
| After `db_bootstrap_only` | `DATABASE_MIGRATE_URL`, `DATABASE_URL` |
| After password rotation | All URLs with that role/password |
| Patroni superuser rotation | `DATABASE_SUPERUSER_URL`, `DATABASE_ADMIN_URL`, PgBouncer `postgres` on apps |

---

## Part G — Remove or retire secrets / keys

| Goal | Action |
|------|--------|
| Stop using a **key** in dotenv | Create new version **without** that line; ensure CI component does not need it |
| Rotate **compromised** password | New DB password + new Vault version + update PgBouncer/api.env as needed |
| **Delete secret version** | Secret detail → version → **Schedule deletion** (OCI waiting period) |
| **Delete entire secret** | Only when no CI uses it; schedule deletion |
| **Delete vault** | Last resort; requires all secrets/keys removed per OCI rules |

**Never** delete the only **Current** version while CI still deploys.

---

## Part H — Troubleshooting

| Symptom | Check |
|---------|--------|
| `oci: command not found` | Part D — install CLI in venv |
| `127.0.0.1:2019` refused | OK if **E2** passes; use `169.254.169.254` for manual metadata |
| `NotAuthenticated` / 403 on E4 | Dynamic group OCID vs **E1** id; policy; wait 5 min |
| `psql` / migrate auth fail | URL encoding; wrong stage (**CURRENT**); bootstrap not run |
| `puja_migrate` login fail | Bootstrap not run or wrong password in Vault vs DB |
| Secret too large | Max ~25 KB per bundle (Oracle limit) — trim comments |

---

## Part I — GitHub Actions (production only)

After the **`feature/vault-prod-deploy`** workflow merge:

| Step | What happens |
|------|----------------|
| Self-hosted jobs on **cache-1** | `prod_runner_entrypoint.sh` → `load_prod_orchestrator_from_vault.sh` → exports dotenv from **`prod-orchestrator-env`** |
| `deploy-prod.yml` | **No** `secrets.DATABASE_*` or `secrets.PROD_APP*_SSH` — optional `environment: production` for approval only |
| Staging | **`deploy-staging.yml` unchanged** — still `STAGING_*` GitHub secrets |
| Dev laptop | **Do not** enable Vault loader; local `.env` only |

**Scripts:** [`scripts/linux/prod_runner_entrypoint.sh`](../../scripts/linux/prod_runner_entrypoint.sh) · [`scripts/linux/load_prod_orchestrator_from_vault.sh`](../../scripts/linux/load_prod_orchestrator_from_vault.sh) · pointer example [`deploy/env/production.vault-pointer.env.example`](../../deploy/env/production.vault-pointer.env.example)

**Cursor rule:** [`.cursor/rules/prod-deploy-vault.mdc`](../../.cursor/rules/prod-deploy-vault.mdc)

---

## Part J — What is **not** in Vault (by design)

| Item | Where |
|------|--------|
| Full API config (Razorpay, S3, KYC, SMS) | **`/etc/mana-guruji/api.env`** on app nodes |
| Admin `NEXT_PUBLIC_API_URL` | **`/etc/mana-guruji/admin.env`** on app nodes |
| Patroni replication/superuser source of truth | **`/etc/patroni/secrets.env`** on db-* (mirror to Vault optional) |
| Redis primary password | **`/etc/mana-guruji/redis.requirepass`** on cache-1 |

---

## Generate PDF (laptop, same as Redis ops doc)

From repo root:

```bash
cd spec/plans
npx --yes md-to-pdf PROD_VAULT_DEPLOY_OPS_LAYMAN.md
```

Output: **`PROD_VAULT_DEPLOY_OPS_LAYMAN.pdf`** alongside the markdown file.

---

## Change log

| Date | Change |
|------|--------|
| 2026-12-04 | Initial layman Vault deploy ops: create, IAM, pin-to-pin tests, version lifecycle |
| 2026-12-04 | Part I: GitHub Actions Vault CI; staging/dev laptop exclusions; Cursor rule |