# pgBackRest + backup bucket — plain language + IAM gap

**Bucket (Terraform):** `mana-guruji-prod-pg-backups` (private) + lifecycle — [`prod_fleet/storage.tf`](../infra/oci/terraform/modules/prod_fleet/storage.tf)  
**App buckets IAM:** [`OCI_OBJECT_STORAGE_IAM.md`](./OCI_OBJECT_STORAGE_IAM.md) (KYC/catalog — **different** identity)  
**Runbook:** [`OCI_PROD_MANUAL_RUNBOOK.md`](./OCI_PROD_MANUAL_RUNBOOK.md) §3.2 steps 7–8

---

## What is pgBackRest? (layman)

Think of your Postgres database as a **ledger**. While the app runs:

1. **WAL (write-ahead log)** = every committed change appended to a log.  
2. **pgBackRest** copies those log files (and periodic full backups) to **cheap object storage** (OCI bucket).

If a disk dies or someone makes a bad migration, you can **restore** the database to a **point in time** — not only “last night’s snapshot.”

That is **disaster recovery**, separate from “the API can upload KYC photos” (which uses a **different** bucket and IAM user).

---

## What runs where (prod)

| Action | Host | Network path |
|--------|------|----------------|
| **WAL `archive-push`** (continuous) | **Patroni primary** (`db-1` or `db-2` after failover) | db node → **Service Gateway** → bucket |
| **Scheduled `backup` full/incr** | **db primary** (preferred) or documented cron | same |
| **Optional backup cron on cache-1** | Allowed **only** if stanza reads live data via HAProxy — **not** a substitute for primary `archive-push` |
| **GitHub runner / API** | **Does not** write pg-backups | — |

**Critical punch-list rule:** `archive_command` runs on **whoever is Patroni leader** — never “only on cache-1.”

---

## The IAM gap (why it was “missing”)

| Piece | Status in repo |
|-------|----------------|
| Bucket exists in Terraform | Yes |
| Lifecycle on bucket | Yes (Terraform) |
| **Who may `PUT` backup objects?** | **Was not documented** — this file fixes that |
| **Separate from API user** | Yes — **must not** reuse `mana-guruji-prod-api` keys for pgBackRest |

Without IAM, pgBackRest fails with **403 / AccessDenied** even though the bucket exists.

---

## Recommended IAM (manual, production)

### 1. Identity (not the app user)

| Step | Action |
|------|--------|
| 1 | Create group `mana-guruji-prod-pgbackrest` |
| 2 | Create IAM user `mana-guruji-prod-pgbackrest` — **no console login** |
| 3 | **Customer secret key** on that user (S3-compatible API) |
| 4 | Store keys in **OCI Vault** or `/etc/pgbackrest.d/` on **db nodes only** — **not** in `api.env` |

### 2. Policy (compartment `mana-guruji-production`)

**Minimum (backup bucket only):**

```text
Allow group mana-guruji-prod-pgbackrest to manage objects in compartment mana-guruji-production where all { target.bucket.name = 'mana-guruji-prod-pg-backups' }
```

**Optional — list bucket / read for restore drills:**

```text
Allow group mana-guruji-prod-pgbackrest to read buckets in compartment mana-guruji-production where all { target.bucket.name = 'mana-guruji-prod-pg-backups' }
```

**Never:** `any-user` on this bucket. **Never:** put backup keys on **app** or **cache** VMs unless that host is explicitly running `pgbackrest backup` with a documented stanza.

### 3. pgBackRest repo config (concept)

On **both** db nodes, `/etc/pgbackrest/pgbackrest.conf` points to:

- `repo1-type=s3`
- `repo1-s3-endpoint=https://<namespace>.compat.objectstorage.ap-hyderabad-1.oraclecloud.com`
- `repo1-s3-bucket=mana-guruji-prod-pg-backups`
- Keys from **pgbackrest** user above

Routing: VCN **Service Gateway** for `OCI Object Storage` — avoids NAT egress charges and matches [`OCI_COST_GUARDRAILS.md`](./OCI_COST_GUARDRAILS.md).

### 4. Verification (P1-RESTORE)

| Step | Pass criterion |
|------|----------------|
| `pgbackrest stanza-create` / `check` on primary | Exit 0 |
| First `pgbackrest backup` | Objects appear in Console → bucket |
| **Restore drill** to scratch volume | `psql` spot-check — punch **P1-RESTORE** |

---

## Later hardening (optional)

| Upgrade | Benefit |
|---------|---------|
| **Dynamic group** + **instance principal** on `db-*` compute | No long-lived S3 keys on disk |
| Separate **restore** role with `read` only | Safer ops |

---

## Related gaps still execution-time

- [ ] Patroni `archive_command` on **leader** after first failover test  
- [ ] pgBackRest config **not** in git as Ansible yet — manual runbook until role **A5**  
- [ ] `verify_staging_storage.py` tests **app** buckets — add one-off `pgbackrest info` for backup path  

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Initial — layman + IAM statements for pg-backups bucket |