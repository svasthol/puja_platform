# Phase G2 — step-by-step (layman walkthrough)

**Goal:** Put a **GitHub Actions runner** on **cache-1** so production deploys can run **from inside your private network** (not from GitHub’s cloud).

**Time:** ~1–2 hours first time (plus waiting for Terraform apply on your laptop).

**SSOT detail:** [`PROD_RUNNER_CACHE1_INSTALL.md`](./PROD_RUNNER_CACHE1_INSTALL.md)

---

## What you are building (plain language)

| Piece | Where | Why |
|--------|--------|-----|
| **Bastion + SSH** | Your laptop → cache-1 | You already did this (Phase J). |
| **Folders + git + Python** | cache-1 | Runner needs a copy of the code to run scripts. |
| **Deploy SSH key** | cache-1 → app-1, app-2 | Runner SSHes to app servers to deploy. |
| **GitHub runner service** | cache-1 | Picks up jobs from GitHub. |
| **GitHub secrets** | GitHub website | Tells the workflow how to reach app-1 / app-2. |

**Not in G2:** Installing Postgres/Redis on db/cache (that is **Phase D**). Some smoke tests need Phase D later.

---

## Numbers to keep on your desk

| Host | Private IP |
|------|------------|
| **cache-1** | `10.50.2.144` |
| **app-1** | `10.50.1.167` |
| **app-2** | `10.50.1.207` |

**Repo (production CD):** `https://github.com/svasthol/puja_platform.git`  
**Path on cache-1:** `/opt/mana-guruji/src/puja_platform`  
**Note:** Your laptop may also use the parent `Guruji` monorepo; the **runner and `deploy-prod.yml` attach to `puja_platform`**.

---

## Part A — Every time you work on prod (Windows laptop)

### A1. New Bastion session (sessions expire in ~3 hours)

1. Open browser → **Oracle Cloud** → region **India South (Hyderabad)**.
2. **Identity & Security** → **Bastion** → **mana-guruji-prod-bastion**.
3. **Sessions** → **Create session**:
   - Type: **Managed SSH**
   - Target: **cache-1**
   - Port: **22**
   - User: **opc**
   - SSH public key: paste from `C:\Users\<you>\.ssh\id_ed25519.pub`
4. Copy the **session OCID** (`ocid1.bastionsession...`) — **not** the bastion resource OCID.
5. Edit `infra\oci\scripts\prod-bastion.config.ps1`:
   - `ProdBastionSessionOcid` = new session OCID.

### A2. Connect

```powershell
cd C:\OM\Guruji\mana_guruji\puja_platform
.\infra\oci\scripts\Connect-ProdFleet.ps1 cache-1
```

**Success:** prompt looks like `[opc@cache-1 ~]$`

**Leave this PowerShell window open** while you work on cache-1.

---

## Part B — On cache-1: folders and tools (one-time)

Type these **in the SSH window** (cache-1), not on Windows.

### B1. Create directories

```bash
sudo mkdir -p /opt/mana-guruji/src /opt/mana-guruji/actions-runner
sudo chown -R opc:opc /opt/mana-guruji
```

### B2. Install git and Python 3.12

```bash
sudo dnf install -y git python3.12 python3.12-devel
python3.12 --version
```

You should see Python **3.12.x**.

### B3. Create Python virtual environment

```bash
python3.12 -m venv /opt/mana-guruji/venv
/opt/mana-guruji/venv/bin/python --version
```

---

## Part C — Clone the repository (one-time)

Private GitHub repo: use a **Personal Access Token (PAT)** or SSH key. Easiest for beginners: **HTTPS + PAT**.

### C1. On GitHub (browser)

1. GitHub → your profile → **Settings** → **Developer settings** → **Personal access tokens** → **Fine-grained** (or classic **repo** read).
2. Create token with **read access** to `svasthol/puja_platform`. Copy the token (shown once).

### C2. On cache-1

```bash
cd /opt/mana-guruji/src
git clone https://github.com/svasthol/puja_platform.git puja_platform
cd /opt/mana-guruji/src/puja_platform
```

When asked for password, paste the **token** (not your GitHub password). Username = your GitHub username.

### C3. Correct branch

```bash
git fetch origin
git checkout dev
# or: git checkout main   — use the branch you deploy from
git pull
pwd
```

**Success:** `pwd` is `/opt/mana-guruji/src/puja_platform` and `git status` works.

---

## Part D — Deploy key (cache-1 → app servers) — **critical**

The runner on cache must SSH to **app-1** and **app-2** without a password.

### D1. Generate key **on cache-1**

```bash
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_prod_deploy -N ""
cat ~/.ssh/id_ed25519_prod_deploy.pub
```

Copy the **entire one line** (starts with `ssh-ed25519`).

### D2. Add keys to all VMs (from your **Windows laptop**, not cache)

1. On laptop, show your **laptop** public key:
   ```powershell
   Get-Content $env:USERPROFILE\.ssh\id_ed25519.pub
   ```
2. Open (gitignored):  
   `infra\oci\terraform\environments\production\terraform.tfvars`
3. Set `ssh_public_key` to **two lines** (laptop + deploy), for example:

   ```hcl
   ssh_public_key = <<-EOKEY
   ssh-ed25519 AAAA... your-laptop-key-from-step-1
   ssh-ed25519 AAAA... deploy-key-from-cache-step-D1
   EOKEY
   ```

4. Add deploy key to **app-1** and **app-2** only (OCI **cannot** change `ssh_authorized_keys` on running VMs; **do not** `terraform apply` instance replace).

   **Option A — Console (easiest):**

   1. Oracle Cloud → **Compute** → **Instances** → **app-1** → **Edit** (or **Actions** → edit).
   2. Under **SSH keys** / **Authorized keys** → **Add** → paste the **deploy** public key from cache (`cat ~/.ssh/id_ed25519_prod_deploy.pub`).
   3. Save. Repeat for **app-2**.

   **Option B — From cache-1** (if Console has no “Add key”):

   1. On cache: copy your **laptop private key** once into `~/.ssh/id_laptop_bootstrap` (`chmod 600`).
   2. Run:

   ```bash
   cd /opt/mana-guruji/src/puja_platform
   chmod +x scripts/linux/prod_append_deploy_key_on_apps.sh
   ./scripts/linux/prod_append_deploy_key_on_apps.sh
   rm -f ~/.ssh/id_laptop_bootstrap
   ```

   `Add-ProdFleetSshMetadata.ps1` only **prints** keys — OCI API rejects metadata updates.

### D3. Test from cache-1 (after apply)

Still on cache-1 SSH:

```bash
ssh -i ~/.ssh/id_ed25519_prod_deploy -o BatchMode=yes -o StrictHostKeyChecking=accept-new \
  opc@10.50.1.167 hostname
ssh -i ~/.ssh/id_ed25519_prod_deploy -o BatchMode=yes -o StrictHostKeyChecking=accept-new \
  opc@10.50.1.207 hostname
```

**Success:** prints `app-1` and `app-2` (no password prompt).

If **Permission denied**, re-check `terraform.tfvars` and apply. Wait 1–2 minutes and retry.

### D4. Optional: shorten future SSH

```bash
cat >> ~/.ssh/config <<'EOF'
Host app-1-prod
  HostName 10.50.1.167
  User opc
  IdentityFile ~/.ssh/id_ed25519_prod_deploy
Host app-2-prod
  HostName 10.50.1.207
  User opc
  IdentityFile ~/.ssh/id_ed25519_prod_deploy
EOF
chmod 600 ~/.ssh/config
```

Test: `ssh -o BatchMode=yes app-1-prod hostname`

---

## Part E — GitHub Actions self-hosted runner

### E1. GitHub website — create runner registration

1. Open `https://github.com/svasthol/puja_platform`
2. **Settings** → **Actions** → **Runners** → **New self-hosted runner**
3. Choose:
   - **Linux**
   - **ARM64** (Ampere — matches your A1 VMs)
4. **Do not close the page** — it shows `curl` + `tar` + `./config.sh` commands.

### E2. On cache-1 — install runner

```bash
cd /opt/mana-guruji/actions-runner
```

Copy/paste the **download** lines from GitHub (version changes over time).

Then run `./config.sh` exactly as GitHub shows, with these **extra flags**:

- `--labels self-hosted,Linux,ARM64,production`
- `--name cache-1-prod`
- `--work _work`
- Use the **one-time token** from the GitHub page before it expires.

Example shape (token and version will differ):

```bash
./config.sh --url https://github.com/svasthol/puja_platform \
  --token PASTE_TOKEN_FROM_GITHUB \
  --labels self-hosted,Linux,ARM64,production \
  --name cache-1-prod --work _work
```

### E3. Install as a system service (starts on boot)

```bash
sudo ./svc.sh install opc
sudo ./svc.sh start
sudo ./svc.sh status
```

### E4. Confirm in GitHub UI

**Settings → Actions → Runners** — **cache-1-prod** should be **Idle** (green).

**Recommended:** In org or repo settings, limit this runner to **1 concurrent job** if the option exists.

---

## Part F — GitHub **production** environment (secrets & variables)

1. GitHub repo → **Settings** → **Environments** → **New environment** → name: `production`
2. Add **secrets**:

| Name | Value |
|------|--------|
| `PROD_APP1_SSH` | `opc@10.50.1.167` |
| `PROD_APP2_SSH` | `opc@10.50.1.207` |

Add `DATABASE_URL` / `DATABASE_ADMIN_URL` **later** (Phase D when Postgres is up).

3. Add **variables** (same environment):

| Name | Value |
|------|--------|
| `PROD_DEPLOY_ENABLED` | `false` |
| `PROD_PREFLIGHT_LIVE_ENABLED` | `false` |
| `PROD_REPO_DIR` | `/opt/mana-guruji/src/puja_platform` |
| `PROD_VENV_DIR` | `/opt/mana-guruji/venv` |

Keep deploy **disabled** until Phase D + smoke tests pass.

---

## Part G — Quick checks on cache-1

### G1. Internet (runner talks to GitHub)

```bash
curl -fsS -o /dev/null -w "%{http_code}\n" https://github.com
```

Expect **200** or **301**.

### G2. SSH smoke (after Part D)

```bash
export PROD_APP1_SSH=opc@10.50.1.167
export PROD_APP2_SSH=opc@10.50.1.207
cd /opt/mana-guruji/src/puja_platform
chmod +x scripts/linux/verify_prod_runner_connectivity.sh
export PROD_HAPROXY_HOST=10.50.1.167
./scripts/linux/verify_prod_runner_connectivity.sh
```

**Expected today (before Phase D):**

- OK: GitHub HTTPS, SSH app-1, SSH app-2  
- **FAIL:** HAProxy :5000 — normal until you install the data stack  
- OK or SKIP: app API / preflight — OK if apps not installed yet

That is fine. G2 is **done** when: runner is **Idle** in GitHub + SSH to both apps works.

---

## Part H — Mark G2 done (your checklist)

| ☐ | Item |
|---|------|
| ☐ | `Connect-ProdFleet.ps1 cache-1` works |
| ☐ | `/opt/mana-guruji/{src,venv,actions-runner}` exist |
| ☐ | Repo cloned; `puja_platform` path correct |
| ☐ | `ssh` deploy key works to app-1 and app-2 |
| ☐ | Runner **cache-1-prod** online in GitHub |
| ☐ | `production` environment secrets/variables set (`PROD_DEPLOY_ENABLED=false`) |

Update [`PROD_IMPLEMENTATION_TRACKER.md`](./PROD_IMPLEMENTATION_TRACKER.md) phase **G2** → **Done**.

---

## What’s next (Phase D)

Install **etcd, Patroni, Redis, Sentinel, HAProxy :5000** per [`OCI_PROD_MANUAL_RUNBOOK.md`](./OCI_PROD_MANUAL_RUNBOOK.md). Then re-run `verify_prod_runner_connectivity.sh` until **all** checks pass → enable workflow smokes.

---

## Troubleshooting

| Problem | What to do |
|---------|------------|
| `Connection closed by UNKNOWN port 65535` on laptop | New Bastion **session** OCID; NSG **SSH-BASTION** `10.50.2.0/24` on data NSG; see [`PROD_BASTION_SETUP.md`](./PROD_BASTION_SETUP.md) |
| `Permission denied` cache → app | Deploy pubkey in `ssh_public_key`; terraform apply; wait 2 min |
| `git clone` asks password forever | Use PAT as password; token needs `repo` read |
| Runner offline in GitHub | On cache: `sudo ./svc.sh status`; restart; check NAT (curl github.com) |
| Wrong architecture runner | Must be **ARM64**, not x64 |

---

## Change log

| Date | Change |
|------|--------|
| 2026-12-01 | Initial layman G2 walkthrough |