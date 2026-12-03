# Production Terraform — apply guide (cost + compliance)

**Module:** [`infra/oci/terraform/modules/prod_fleet`](../../infra/oci/terraform/modules/prod_fleet)  
**Environment:** [`infra/oci/terraform/environments/production`](../../infra/oci/terraform/environments/production)  
**Fleet SSOT:** [`infra/oci/fleet.launch.yaml`](../../infra/oci/fleet.launch.yaml) · **Cost:** [`OCI_COST_GUARDRAILS.md`](./OCI_COST_GUARDRAILS.md) · **Punch list:** [`OCI_PRE_GOLIVE_PUNCHLIST.md`](./OCI_PRE_GOLIVE_PUNCHLIST.md)

---

## What Terraform owns (day one)

| Layer | Resources | Cost guardrail |
|-------|-----------|----------------|
| **Network** | VCN `10.50.0.0/16`, public + app + data subnets, IGW, NAT, **Service Gateway** | SGW → Object Storage (no NAT egress for backups) |
| **NSG (P0-NSG)** | App + data NSGs: LB paths **8000/3000**, Patroni **db↔db**, etcd **2379/2380**, Redis **6379**, Sentinel **26379** | No `0.0.0.0/0` on Postgres |
| **Compute (P0-FD)** | 5× `VM.Standard.A1.Flex` with **fault_domain** from fleet YAML | **9 OCPU / 54 GB** baseline |
| **Block** | db-1/db-2 data volumes **100 GB**, **10 VPUs** | G-COST: no UHP |
| **LB** | Flexible LB **min=max 10 Mbps**, backend sets API **8000** + admin **3000**, health **`/health/live`** | G-COST-2 |
| **Storage** | Buckets `kyc`, `catalog`, `pg-backups` + **lifecycle** on backups | G-COST-3 |

**Not in Terraform (manual / Ansible):** WAF attach, OCI Budget alarm, Patroni/etcd/Redis software, TLS cert upload (until `lb_certificate_id` set), Bastion service.

---

## Phased apply (recommended)

Reduces blast radius and verifies quota before 9 OCPU commit.

| Phase | `terraform.tfvars` flags | Delivers |
|-------|--------------------------|----------|
| **A** | `enable_compute=false`, `enable_load_balancer=false` | VCN, NSGs, buckets + lifecycle |
| **B** | `enable_compute=true` | 5 VMs + FD outputs + block volumes |
| **C** | `enable_load_balancer=true`, set `lb_certificate_id` when ready | FLB + backends (HTTPS after cert) |

After **B**, run Ansible/runbook **before** pointing DNS.

---

## Preconditions

0. Read **`STAGING_TERRAFORM_LESSONS_FOR_PROD.md`** — boot quota, A1 capacity, tags, phased apply.  
1. Compartment **`mana-guruji-production`** + quota for **9 OCPU** A1 in Hyderabad AD-1.  
2. `Set-OciConfig.ps1` → `terraform init` auth.  
3. **STG-GATE** passed ([`STG_TO_PROD_PIPELINE.md`](./STG_TO_PROD_PIPELINE.md)) — don't skip.  
4. Budget **G-COST-1** created in Console (Terraform cannot create budgets in all tenancies).  
5. `ssh_ingress_cidrs` **empty** if using **OCI Bastion** (recommended).

---

## Cost discipline (enforced in module)

| Check | Mechanism |
|-------|-----------|
| LB bandwidth | `terraform_data` precondition: **min == max == 10** |
| LB max | precondition: **≤ 10** Mbps |
| DB VPUs | precondition: **== 10** |
| Boot volumes | **50 GB** default (no 200 GB fat-finger) |
| Paid compute | Documented 9 OCPU; no E4 / 9-VM alternative |

**Do not** set `lb_max_bandwidth_mbps > 10` without finance ticket and plan update.

---

## Post-apply checklist

| Step | Evidence |
|------|----------|
| `terraform output fleet_fault_domains` | Matches punch-list FD table (**P0-FD**) |
| `terraform output fleet_private_ips` | [`OCI_COMPUTE_FLEET.md`](./OCI_COMPUTE_FLEET.md) inventory |
| `terraform output reserved_public_ip` | DNS `api` / `admin` (**P1-LB-IP**) — associate reserved IP to LB in Console if not auto-linked |
| Console verify LB **max Mbps = 10** | Screenshot (**G-COST-2**) |
| NSG rules vs runbook §2 | Spot-check (**P0-NSG**) |
| `verify_staging_storage.py --strict` adapted for prod buckets | **P1-IAM** |

---

## Reserved public IP + HTTPS

1. `terraform output reserved_public_ip` (resource created when `enable_reserved_lb_ip=true`).  
2. Console: assign reserved IP to Flexible LB if needed.  
3. Import/upload cert → set `lb_certificate_id` → re-apply for `oci_lb_listener.https_api`.  
4. WAF policy attach — **manual** ([`WAF_EDGE_TRAFFIC.md`](./WAF_EDGE_TRAFFIC.md)).

---

## State

MVP uses **local state** in `environments/production/` (gitignored). Before team apply, migrate to **OCI Object Storage** backend (see `backend.tf` comment).

---

## CI

PRs: [`.github/workflows/infra-terraform-prod.yml`](../../.github/workflows/infra-terraform-prod.yml) runs `terraform fmt -check` + `validate` + `plan` (when configured).

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Initial `prod_fleet` module + production environment |