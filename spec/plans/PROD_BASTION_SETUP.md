# Production OCI Bastion (P1-JUMP)

**When:** After Phase **C** (fleet VMs up). **Before:** [`PROD_RUNNER_CACHE1_INSTALL.md`](./PROD_RUNNER_CACHE1_INSTALL.md).

**Cost:** Bastion is **metered** (not Always Free). Delete the bastion resource when idle to limit spend.

---

## Option 1 — Terraform (recommended)

In `terraform.tfvars` (gitignored):

```hcl
enable_bastion = true
bastion_client_cidr_allow_list = ["<your-public-ip>/32"]
```

```powershell
. .\infra\oci\scripts\Set-OciConfig.ps1
.\infra\oci\scripts\Invoke-ProdTerraform.ps1 -Action plan -PlanFile phase-jump-bastion.tfplan
.\infra\oci\scripts\Invoke-ProdTerraform.ps1 -Action apply -PlanFile phase-jump-bastion.tfplan
```

**Plan expects:** 1 bastion + in-place **update** on 5 instances (Bastion plugin). No destroys if only `agent_config` changes.

**Target subnet:** `data-private` — create session with target **cache-1** for daily use. **db-*** / **app-***: `Connect-ProdFleet.ps1` hops **cache-1 → target** (Managed SSH cannot `-W` to other VMs on the same session). **db-*** hop uses **ssh-agent** (`ssh-add` laptop key). **app-*** hop uses **deploy key** on cache.

---

## Option 2 — Console only

1. **Bastion** → Create — VCN `mana-guruji-prod-vcn`, target subnet **data-private**, client CIDR your `/32`.
2. Enable **Bastion** plugin on each instance: Compute → instance → **Oracle Cloud Agent** → Bastion = Enabled.
3. **Sessions** → Managed SSH → target `10.50.2.144`, user `opc`, your SSH public key.

---

## First session (cache-1)

| Field | Value |
|-------|--------|
| Target IP | `10.50.2.144` |
| Port | 22 |
| User | `opc` |
| Key | Same as Terraform `ssh_public_key` |

Use the `ssh` command from the session details in Console.

---

## Quick connect (Windows)

1. Copy `infra/oci/scripts/prod-bastion.config.ps1.example` → `prod-bastion.config.ps1`
2. Set **`ProdBastionSessionOcid`** from Console → Bastion → Sessions (new OCID each session)
3. Run:

```powershell
cd C:\OM\Guruji\mana_guruji\puja_platform
.\infra\oci\scripts\Connect-ProdFleet.ps1 cache-1
.\infra\oci\scripts\Connect-ProdFleet.ps1 app-1
.\infra\oci\scripts\Connect-ProdFleet.ps1 db-1
```

**App nodes:** script hops **Bastion → cache-1 → app-*** (data-private Bastion cannot target app-private IPs directly).

---

## Home public IP changed (router reboot / power cut)

Bastion only accepts your laptop from **`bastion_client_cidr_allow_list`** (a `/32`). NSG rules for your home IP are **separate** and do not fix Bastion login.

### Console — update allowlist (no Terraform)

Oracle does **not** put **Edit** in the left sidebar. Use the **bastion details** page for the resource itself (not the **Sessions** tab).

1. Hamburger **☰** → **Identity & Security** → **Bastion**
2. Compartment: **mana-guruji-production** → click **mana-guruji-prod-bastion** (the name link)
3. Stay on tab **Details** (not Sessions)
4. Top-right of the page (title row with the green **Active** badge):
   - **Edit** button, **or**
   - **Actions** ▾ → **Edit** / **Update bastion**
5. **CIDR block allowlist** → add your `/32` (type IP/cidr, press **Enter** so it becomes a chip), remove stale chips
6. **Save changes**
7. **Sessions** tab → **Create session** (Managed SSH → cache-1) — allowlist changes apply to **new** sessions

If no **Edit** appears: wrong page (Sessions list only), missing IAM policy, or use CLI below.

```powershell
. .\infra\oci\scripts\Set-OciConfig.ps1
oci bastion bastion update --bastion-id "ocid1.bastion.oc1.ap-hyderabad-1.amaaaaaaqscm3aia7vcn6lesbshnxrqsboinpglfy3sriihux55g2hbvizwq" `
  --client-cidr-list '["106.222.228.227/32"]' --force
```

Replace IP and bastion OCID if yours differ (Bastion → Details → copy **OCID**).

| Step | Where | Action |
|------|--------|--------|
| 1 | Laptop | Current IP: `curl https://api.ipify.org` |
| 2 | Console **or** `terraform.tfvars` | Allowlist `/32` (Console Edit **or** `bastion_client_cidr_allow_list` + apply) |
| 3 | Console | **Sessions** → **Create** new Managed SSH → **cache-1** |
| 4 | `prod-bastion.config.ps1` | `ProdBastionSessionOcid` = **new** `ocid1.bastionsession...` |
| 5 | Laptop | `Connect-ProdFleet.ps1 cache-1` |

Optional: keep **two** `/32` in the allowlist list while your ISP is flaky.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|--------|----------------|-----|
| `Permission denied (publickey)` @ `host.bastion...` | **Bastion resource** OCID in config, or wrong key | Use `ocid1.bastionsession...` + laptop `id_ed25519` |
| `Connection closed by UNKNOWN port 65535` | Bastion OK; **TCP/22 blocked** on target | Allow **data-private** CIDR (`10.50.2.0/24`) on **NSG-data** rule **SSH-BASTION** and data subnet security list (Terraform `enable_bastion` adds both). Until apply: Console → VCN → **Default Security List** → ingress TCP **22** from `10.50.2.0/24` |
| `Permission denied` on `opc@10.50.2.144` | Laptop pubkey not in `ssh_public_key` | Add key to `terraform.tfvars` → apply (instance metadata) |

OCI evaluates **subnet security list AND NSG** — both must allow the Bastion hop.

---

## Evidence

- Punch-list **P1-JUMP**: screenshot or log line `hostname` on cache-1.
- Tracker phase **J** → Done.