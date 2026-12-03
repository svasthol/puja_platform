# Production NSG matrix (runbook ↔ Terraform)

**SSOT rules:** [`OCI_PROD_MANUAL_RUNBOOK.md`](./OCI_PROD_MANUAL_RUNBOOK.md) §2  
**Terraform:** [`infra/oci/terraform/modules/prod_fleet/nsgs.tf`](../../infra/oci/terraform/modules/prod_fleet/nsgs.tf)  
**Gate:** punch-list **P0-NSG** — attach plan excerpt or Console screenshot per row.

**NSGs:** `nsg-app` (app-1, app-2), `nsg-data` (db-*, cache-1). LB backends use **private** app IPs (ingress from **VCN CIDR** on :8000 / :3000).

**Console readability:** Each Terraform rule sets OCI **`description`** to the matrix **ID** prefix (e.g. `LB-API: …`, `HAPXY-D: …`). NSG resources carry `freeform_tags.mana_guruji_nsg_note` for tier purpose.

---

## Matrix

| ID | From (tier) | To (tier) | Ports | Purpose | TF resource(s) |
|----|-------------|-----------|-------|---------|----------------|
| LB-API | VCN / LB path | app | 8000 | API HTTP from FLB | `app_from_vcn_8000` |
| LB-ADM | VCN / LB path | app | 3000 | Admin UI | `app_from_vcn_3000` |
| SSH-OPS | Internet CIDR | app / data | 22 | Optional operator `/32` (direct SSH if used) | `app_ssh`, `data_ssh` |
| SSH-BASTION | data-private CIDR | data | 22 | OCI Bastion Managed SSH hop to cache/db | `data_ssh_bastion_subnet` + `data_private` security list |
| SSH-DEP | data (runner) | app | 22 | Deploy orchestration from **cache-1** | `data_ssh_app` |
| PG-APP | app | data | 5432 | HAProxy → Postgres | `app_to_data_5432` |
| PG-REP | data | data | 5432 | Patroni replication | `db_replication_5432` |
| PAT-REST-A | app | data | 8008 | Patroni REST from app | `app_to_data_8008` |
| PAT-REST-D | data | data | 8008 | Patroni REST db↔db | `db_patroni_rest_8008` |
| HAPXY | app | app | 5000 | HAProxy peer / migrate path | `app_haproxy_5000` |
| HAPXY-D | data | app | 5000 | Runner **cache-1** → HAProxy migrate | `data_haproxy_5000` |
| REDIS-C | app | data | 6379 | App → Redis primary | `app_redis_6379` |
| REDIS-R | data | app | 6379 | cache-1 ↔ **app-2** replica | `data_redis_app_replica` |
| ETCD-C-D | app | data | 2379 | Client to etcd on cache | `etcd_client` |
| ETCD-P-D | app | data | 2380 | Peer app → cache | `etcd_peer` |
| ETCD-D-D | data | data | 2379 | Patroni db → etcd cache | `patroni_etcd_2379` |
| ETCD-D-D-P | data | data | 2380 | Peer on data (cache) | `etcd_peer_data` |
| ETCD-D-A | data | app | 2379–2380 | db / cache ↔ etcd on app | `app_etcd_from_data` |
| ETCD-A-A | app | app | 2379–2380 | **app-1 ↔ app-2** etcd raft | `app_etcd_peer` |
| SENT-D-A | data | app | 26379 | Sentinel on app | `app_sentinel_from_data` |
| SENT-A-D | app | data | 26379 | Sentinel ↔ cache | `sentinel_26379` |
| SENT-A-A | app | app | 26379 | Sentinel mesh on app | `app_sentinel_peer` |

**Not in NSG:** PgBouncer **:6432** (127.0.0.1 only).

**Runner (cache-1) deploy path:** NSG does **not** need cache → db **:22** or cache → db **:5432** for [`deploy-prod.yml`](../../.github/workflows/deploy-prod.yml). Schema changes use **HAPXY-D** only.

**Egress:** app + data **egress all** (MVP) — app tier NAT for GitHub runner, webhooks egress.

---

## After apply

1. `terraform plan` — no unexpected `0.0.0.0/0` ingress on **5432**.  
2. Spot-check **ETCD-A-A**, **REDIS-R**, **HAPXY-D**, **SSH-DEP** in Console.  
3. File evidence under **P0-NSG** in [`OCI_PRE_GOLIVE_PUNCHLIST.md`](./OCI_PRE_GOLIVE_PUNCHLIST.md).