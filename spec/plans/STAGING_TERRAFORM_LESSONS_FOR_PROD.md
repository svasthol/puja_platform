# Staging Terraform lessons — do **not** repeat on prod

**Source:** [`OCI_INFRA_STATUS.md`](./OCI_INFRA_STATUS.md) troubleshooting + staging apply history.  
**Use at:** first prod `terraform plan` / apply review.

---

## Lessons (P0 for prod apply)

| # | Staging bug / surprise | Prod prevention |
|---|------------------------|----------------|
| **L1** | **`bootVolumeQuota` 400** — tenancy boot volume count/GB exhausted | Before phase B compute: run `Check-OciBootVolumeQuota.ps1`; delete **orphan Available** boot volumes; confirm **9×50 GB** fits quota |
| **L2** | **`Out of host capacity` (A1)** — not a code bug; AD has no Ampere host | **Retry** off-peak; Hyderabad **single AD** — cannot AD-hop; budget **48–72h** retries; prod needs **paid A1 quota** signed before burn-in |
| **L3** | **Partial apply** — VCN exists, instance failed | **Phased apply** (network → compute); `terraform apply` again only adds failed resources; **never** parallel Console + Terraform create same VM |
| **L4** | **Tag keys with `.`** → `InvalidParameter` | Prod module already uses `mana_guruji_*` underscores only — **never** dotted freeform tag keys |
| **L5** | **Boot volume &lt; 50 GB** | OL9 aarch64 image **minimum 50 GB** — prod `boot_volume_gb` default **50** (do not trim) |
| **L6** | **Laptop sleep** — retry loop stops | Prod apply: **one-shot** apply sessions or CI plan; don’t rely on overnight laptop retry for **prod** cut |
| **L7** | **State drift** — Console edits | Prod: local state MVP → migrate to **Object Storage** backend before multi-operator; plan on every PR (`infra-terraform-prod.yml`) |
| **L8** | **SSH / CIDR `0.0.0.0/0` on staging** | Prod: **empty** `ssh_ingress_cidrs` + **OCI Bastion**; no copy-paste staging tfvars |
| **L9** | **Redis micro on wrong OL package** — `docker` RPM ≠ Docker CE | Prod cache: use **`deploy/production/install_redis_docker_cache1.sh`** (Docker CE repo pattern from staging micro) |
| **L10** | **Developer CIDRs in tfvars** | Prod: no `developer_allowed_cidrs` on db/redis; app **8000/3000** from **VCN/LB** only |

---

## Prod-only checks staging didn’t need

| Check | Why |
|-------|-----|
| **`fault_domain`** on every instance | P0-FD — staging single VM didn’t pin FD |
| **NSG matrix** sign-off | Multi-tier mesh — staging used security lists |
| **G-COST preconditions** | LB 10 Mbps, DB VPUs=10 in Terraform |
| **Service Gateway** route | pgBackRest + S3 API without NAT |

---

## Apply discipline

1. `Set-OciConfig.ps1` → `terraform init` → `plan` → save plan artifact.  
2. Phase A without compute — verify buckets + NSG rules in plan.  
3. Phase B compute — verify **5** instances, **FD** attributes in plan output.  
4. **Do not** fix prod capacity by switching prod fleet to **E4** without SSOT change ticket.

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Initial — distilled from staging incidents |