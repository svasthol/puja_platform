# Phase F — app runtime (production-grade walkthrough)

**Goal:** API + split Celery + beat (app-1) + admin UI on **app-1** / **app-2**, with **`/etc/mana-guruji/api.env`** on disk — same discipline as staging, prod values.

**You already finished (Phase E):** `db_provision_only` → `db_bootstrap_only` → **`db_migrate_only`** green ✅

**SSOT pipeline after F:** [`PROD_DEPLOY_PIPELINE.md`](./PROD_DEPLOY_PIPELINE.md) — orchestrator **cache-1** + Vault; apps never use GitHub fleet secrets.

**Related:** [`PROD_REDIS_OPS_LAYMAN.md`](./PROD_REDIS_OPS_LAYMAN.md) · [`PROD_VAULT_DEPLOY_OPS_LAYMAN.md`](./PROD_VAULT_DEPLOY_OPS_LAYMAN.md) · [`STAGING_CONFIG_ROLLOUT.md`](./STAGING_CONFIG_ROLLOUT.md) (same variable names)

---

## Fleet map (Hyderabad prod)

| Host | Private IP | Phase F role |
|------|------------|----------------|
| **app-1** | `10.50.1.167` | API, admin, Celery, **RedBeat**, HAProxy :5000, PgBouncer :6432 |
| **app-2** | `10.50.1.207` | API, admin, Celery (no beat) |
| **cache-1** | `10.50.2.144` | Redis primary, CI runner — **no** `api.env` |
| **db-1 / db-2** | data subnet | Patroni — apps reach DB via app HAProxy :5000 |

**SSH path:** Laptop → Bastion → **cache-1** → `ssh opc@10.50.1.167` / `10.50.1.207` (deploy key on cache-1).

---

## F0 — Gate (do not skip)

| ☐ | Check | How |
|---|--------|-----|
| ☐ | **D7 PgBouncer** `:6432` on both apps | `ssh opc@10.50.1.167 'ss -lntp \| grep 6432'` |
| ☐ | **HAProxy** `:5000` local on apps | `ss -lntp \| grep 5000` on app-1 |
| ☐ | **Redis** PONG from app-1 | `redis-cli -h 10.50.2.144 -a '…' ping` |
| ☐ | **Migrate** done | GitHub **Deploy production** job 3 green |
| ☐ | **`puja_app` password** known | Rotated off `dev_password` if go-live |
| ☐ | **S3** prod buckets + IAM key | [`OCI_OBJECT_STORAGE_IAM.md`](./OCI_OBJECT_STORAGE_IAM.md) |

**Automated (on cache-1):** after `git pull` on `main`:

```bash
cd /opt/mana-guruji/src/puja_platform
source scripts/linux/load_prod_orchestrator_from_vault.sh   # sets PROD_APP*_SSH
export REDISCLI_AUTH='your-redis-password'                  # optional
bash scripts/linux/verify_prod_phase_f0.sh
```

If PgBouncer is missing, complete **D7** in [`PROD_PHASE_D_STEP_BY_STEP.md`](./PROD_PHASE_D_STEP_BY_STEP.md) first.

---

## F1 — PgBouncer (app-1, app-2) — if not done in D7

On **each** app node as `opc`:

1. Install package (`dnf install pgbouncer` or PGDG equivalent).
2. Copy example → `/etc/pgbouncer/pgbouncer.ini`: [`deploy/production/pgbouncer.ini.example`](../../deploy/production/pgbouncer.ini.example)  
   - `Mana_Guruji = host=127.0.0.1 port=5000 dbname=Mana_Guruji`
3. Create `/etc/pgbouncer/userlist.txt` with `puja_app` md5 line (match app password).
4. `sudo systemctl enable --now pgbouncer`

**Verify:**

```bash
psql 'postgresql://puja_app:PASSWORD@127.0.0.1:6432/Mana_Guruji' -c 'SELECT 1'
```

**Rule:** Migrations **never** use `:6432` — only runtime `DATABASE_URL` in `api.env`.

---

## F2 — Repo + Python venv on app nodes

Paths must match systemd and CI (`PROD_REPO_DIR` / `PROD_VENV_DIR`):

| Path | Value |
|------|--------|
| Repo | `/opt/mana-guruji/src/puja_platform` |
| Venv | `/opt/mana-guruji/venv` |

**One-time on app-1 and app-2** (as `opc`):

```bash
sudo mkdir -p /opt/mana-guruji/src
sudo chown opc:opc /opt/mana-guruji /opt/mana-guruji/src
git clone -b main https://github.com/svasthol/puja_platform.git /opt/mana-guruji/src/puja_platform
# If monorepo Guruji: clone and cd to .../puja_platform subfolder — match PROD_REPO_DIR everywhere.

cd /opt/mana-guruji/src/puja_platform
python3.12 -m venv /opt/mana-guruji/venv
/opt/mana-guruji/venv/bin/pip install -r requirements.txt
```

Repeat on **app-2** (or let first **`install_systemd`** / **`backend_only`** CI leg sync + `bootstrap_python_runtime.sh` — first-time clone is still manual until Ansible).

---

## F3 — Build `api.env` (laptop → both apps)

1. Copy template: [`deploy/env/production.api.env.example`](../../deploy/env/production.api.env.example)
2. Fill **real** values (openssl / OCI / Razorpay / SMS / KYC / S3).  
   - **`DATABASE_URL`:** `postgresql+psycopg://puja_app:…@127.0.0.1:6432/Mana_Guruji`  
   - **`REDIS_URL`:** `redis://:password@10.50.2.144:6379/0`  
   - **`ALLOWED_ORIGINS`:** prod HTTPS hosts when LB/DNS live (localhost not required on prod).
3. **Validate on laptop** (with venv):

```bash
python scripts/validate_api_env.py /path/to/your/production.api.env
```

Fix all **ERROR** lines before copying.

4. **Install on both apps** (from cache-1 or laptop via scp):

```bash
sudo install -o root -g root -m 600 /tmp/api.env /etc/mana-guruji/api.env
sudo mkdir -p /etc/mana-guruji
```

5. Re-run validate **on app-1** after copy:

```bash
cd /opt/mana-guruji/src/puja_platform
/opt/mana-guruji/venv/bin/python scripts/validate_api_env.py /etc/mana-guruji/api.env
```

6. **Optional:** copy same file to **app-2**.

**Do not** put `SECRET_KEY` / Razorpay / `api.env` in OCI Vault orchestrator secret — Vault stays fleet + `DATABASE_*` for CI only.

---

## F4 — `admin.env` + Firebase (when using admin UI)

```bash
sudo install -o root -g root -m 640 /tmp/admin.env /etc/mana-guruji/admin.env
```

Template: [`deploy/env/production.admin.env.example`](../../deploy/env/production.admin.env.example)

```env
NEXT_PUBLIC_API_URL=https://api.managuruji.in/v1
```

If using FCM: place JSON at `/etc/mana-guruji/firebase-service-account.json` (`chmod 600`).

---

## F5 — Systemd units (once per app node)

**Preferred — GitHub Actions** (cache-1 orchestrator, Vault SSH):

| Setting | Value |
|---------|--------|
| Workflow | **Deploy production** |
| `git_ref` | `main` |
| `component` | **`install_systemd`** |
| `skip_peer` | `false` (both apps) |

This runs [`deploy/production/install_systemd.sh`](../../deploy/production/install_systemd.sh) on **app-2 then app-1** (rolling).

**Manual** (on each app, from repo root):

```bash
bash deploy/production/install_systemd.sh
```

**Beat rule:** enable **`mana-guruji-celery-beat` only on app-1**:

```bash
# app-1 only:
sudo systemctl enable --now mana-guruji-celery-beat
```

`install_systemd.sh` uses **`enable --now`** for API + split workers. Deploy **`celery_only`** / **`full`** fails if workers (or beat on app-1) are not **`active`** after restart. Job 5 also SSH-checks workers + **`GET /health`** (not only `/health/live`).

---

## F6 — Start API (rolling)

**Do not** `systemctl start` before `api.env` exists.

Workflow:

| `component` | What happens |
|-------------|----------------|
| **`backend_only`** | Sync `main`, venv pip, restart **API** on app-2 → app-1 |
| **`celery_only`** | Restart split workers + beat on app-1 |
| **`admin_only`** | `npm ci/build` + restart admin on fleet |

Order for first bring-up:

1. **`backend_only`**
2. **`celery_only`**
3. **`admin_only`** (needs `admin.env` + `install_admin.sh` logic via component)

**Smoke on app-1** (SSH):

```bash
curl -fsS http://127.0.0.1:8000/health/live
curl -fsS http://127.0.0.1:8000/health
```

---

## F7 — Vault `DATABASE_URL` for CI preflight (optional)

If **`PROD_PREFLIGHT_LIVE_ENABLED=true`**, add to **`prod-orchestrator-env`** a line CI can use to ping as **`puja_app`**:

```text
DATABASE_URL=postgresql://puja_app:URL_ENCODED@10.50.1.167:6432/Mana_Guruji
```

(From cache-1, through app-1 PgBouncer — or your documented preflight path.)

New secret **version** → no workflow YAML change.

---

## F8 — Phase F done checklist

| ☐ | Item |
|---|------|
| ☐ | `api.env` identical policy on app-1 & app-2 (runtime URLs) |
| ☐ | `validate_api_env.py` exit 0 on both |
| ☐ | API `health/live` + `health` OK on both apps (localhost) |
| ☐ | Celery units active; **one** beat on app-1 |
| ☐ | Admin `:3000` responds (if deployed) |
| ☐ | **Not Phase F:** public LB, DNS, TLS, WAF, webhooks → **Phase G/H** |

---

## CI quick reference (after F3–F5)

| Step | `component` |
|------|-------------|
| Units | `install_systemd` |
| API | `backend_only` |
| Workers | `celery_only` |
| Admin | `admin_only` |
| Full rolling release (no DB provision) | `full` |

Always **Run workflow** on **`main`** after merging workflow fixes — do not **Re-run** old runs (frozen YAML).

---

## When stuck

| Symptom | Check |
|---------|--------|
| API won’t start | `journalctl -u mana-guruji-api -n 80` — Settings validation |
| DB connection errors | `DATABASE_URL` uses **127.0.0.1:6432** on app; PgBouncer pools to :5000 |
| Redis errors | Password, NSG cache↔app **6379**, `REDIS_URL` host `10.50.2.144` |
| Deploy skips fleet | Repository var **`PROD_DEPLOY_ENABLED=true`** |
| SSH from CI fails | Vault `PROD_APP*_SSH`, key on cache-1 |

---

## Change log

| Date | Change |
|------|--------|
| 2026-12-05 | Initial Phase F walkthrough + `production.api.env.example` |