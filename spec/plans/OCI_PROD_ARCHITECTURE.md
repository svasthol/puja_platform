# Production architecture — crystal view (Option B, Hyderabad)

**Status:** Design SSOT for implementation. **Not** “live” until Terraform apply + stack install + P0 sign-off.  
**Fleet numbers:** [`infra/oci/fleet.launch.yaml`](../../infra/oci/fleet.launch.yaml) · **NSG:** [`OCI_PROD_NSG_MATRIX.md`](./OCI_PROD_NSG_MATRIX.md) · **Build order:** [`OCI_PROD_TERRAFORM.md`](./OCI_PROD_TERRAFORM.md) · **CI:** [`PROD_DEPLOY_PIPELINE.md`](./PROD_DEPLOY_PIPELINE.md)

**Region:** `ap-hyderabad-1` · **VCN:** `10.50.0.0/16` · **Compartment:** `mana-guruji-production`

---

## 1. One-page mental model

```text
                    Internet
                        │
              ┌─────────▼─────────┐
              │  Flexible LB      │  TLS :443, cap 10 Mbps (G-COST)
              │  (public subnet)  │  → backends app :8000 / :3000
              └─────────┬─────────┘
                        │  VCN private paths
     ┌──────────────────┼──────────────────┐
     │     app-private subnet              │
     │  ┌─────────┐    ┌─────────┐         │
     │  │ app-1   │◄──►│ app-2   │  :5000 HAProxy peer
     │  │ FD-2    │    │ FD-3    │  :6432 PgBouncer (local)
     │  │ api celery beat admin   │ redis replica
     │  │ etcd sentinel haproxy   │         │
     │  └────┬────┴────┬──────────┘         │
     └───────┼─────────┼────────────────────┘
             │         │
             │    data-private subnet
             │  ┌──────┴──────┬─────────┐
             │  │ db-1  db-2  │ cache-1 │
             │  │ FD-1  FD-2  │ FD-1    │
             │  │ Patroni PG  │ Redis*  │
             │  │ 100GB vol   │ Docker  │
             │  └──────┬──────┘ etcd    │
             │         │        │ Sentinel │
             │         │        │ GH Runner│
             └─────────┴────────┴──────────┘
                        │
            Service Gateway ──► Object Storage
            NAT ──► GitHub, Razorpay, SMS, FCM
```

\* Redis primary = **Docker** `redis:7.2-alpine` on cache-1.

---

## 2. Fleet table (compute)

| Host | FD | OCPU/RAM | Subnet | NSG | Primary role |
|------|-----|----------|--------|-----|----------------|
| **app-1** | 2 | 2 / 12 GB | app-private | app | API :8000, Admin :3000, Celery, **RedBeat**, HAProxy :5000, PgBouncer :6432, etcd, Sentinel |
| **app-2** | 3 | 2 / 12 GB | app-private | app | Same except **no beat**; **Redis replica** |
| **db-1** | 1 | 2 / 12 GB | data-private | data | PostgreSQL 16 + PostGIS + **Patroni**; 100 GB data vol |
| **db-2** | 2 | 2 / 12 GB | data-private | data | Patroni replica |
| **cache-1** | 1 | 1 / 6 GB | data-private | data | Redis primary (Docker), etcd, Sentinel, optional pgBackRest cron; **GitHub runner** |

**Public IPs:** default **none** on all hosts; LB has public/reserved IP. Ops: **OCI Bastion**.

---

## 3. North–south (users → product)

```mermaid
flowchart LR
  subgraph internet [Internet]
    Users[Mobile / Web]
    GH[GitHub Actions]
  end
  subgraph edge [Edge]
    LB[Flexible LB :443]
    WAF[WAF manual attach]
  end
  subgraph app [App tier]
    A1[app-1 :8000 :3000]
    A2[app-2 :8000 :3000]
  end
  Users --> WAF --> LB
  LB -->|HTTP :8000| A1
  LB -->|HTTP :3000 admin host| A1
  LB --> A2
  GH -->|outbound HTTPS| Cache[cache-1 runner]
```

| Path | Protocol | Termination |
|------|----------|-------------|
| `api.*` → API | HTTPS → HTTP **:8000** | TLS at LB |
| `admin.*` → Admin | HTTPS → HTTP **:3000** | TLS at LB |
| Health | GET `/health/live` | LB → app :8000 |

---

## 4. East–west (application data paths)

```mermaid
flowchart TB
  subgraph app1 [app-1 / app-2]
    API[FastAPI :8000]
    PGB[PgBouncer :6432 localhost]
    HAP[HAProxy :5000]
    Cel[Celery workers]
  end
  subgraph data [Data tier]
    DB1[(db-1 Patroni)]
    DB2[(db-2 Patroni)]
    Redis[(cache-1 Redis :6379)]
    ETCD[etcd x3]
  end
  API --> PGB --> HAP
  HAP -->|primary only| DB1
  HAP -.->|standby| DB2
  DB1 <-->|:5432 replication| DB2
  DB1 & DB2 -->|DCS :2379| ETCD
  API & Cel -->|REDIS_URL| Redis
```

| Client | Target | Port | Purpose |
|--------|--------|------|---------|
| App (runtime) | `127.0.0.1` | **6432** | PgBouncer → pool |
| PgBouncer | `127.0.0.1` | **5000** | HAProxy |
| HAProxy | db leader | **5432** | SQL to **primary** |
| Migrate (cache runner) | app-1 HAProxy | **5000** | `puja_migrate` — **never 6432** |
| App / Celery | cache-1 | **6379** | Redis (password) |
| Patroni | etcd members | **2379 / 2380** | Leader election |
| db ↔ db | | **5432 / 8008** | Replication + REST |

---

## 5. Control plane (etcd + Patroni + Sentinel)

```text
etcd cluster (quorum 2/3):
  app-1 (FD-2) ──┬── 2380 peer mesh ──┬── app-2 (FD-3)
                 │                  │
                 └──── cache-1 (FD-1)

Patroni: db-1, db-2 ──registers──► etcd :2379
PostgreSQL: exactly ONE leader via Patroni

Redis + Sentinel:
  primary: cache-1 (Docker)
  replica: app-2
  sentinels: app-1, app-2, cache-1 :26379
  MVP: apps use static REDIS_URL → manual failover step (P1-REDIS)
```

Detail: [`OCI_ETCD_PATRONI.md`](./OCI_ETCD_PATRONI.md)

---

## 6. CI/CD (release path — not customer traffic)

```mermaid
sequenceDiagram
  participant GHA as GitHub Actions
  participant Cache as cache-1 runner
  participant App2 as app-2
  participant App1 as app-1
  participant DB as Postgres via :5000
  GHA->>Cache: job queued outbound
  Cache->>DB: migrate.sh once DATABASE_ADMIN_URL
  Cache->>App2: SSH rolling first
  Cache->>App1: SSH api celery admin beat
```

| Job | Runs on | Touches |
|-----|---------|---------|
| preflight-repo | GitHub hosted | scripts only |
| preflight-live, migrate | cache-1 | DB via **:5000** |
| backend, celery, admin | cache-1 orchestrates | **SSH app-2 → app-1** |

Install: [`PROD_RUNNER_CACHE1_INSTALL.md`](./PROD_RUNNER_CACHE1_INSTALL.md)

---

## 7. Object Storage & IAM (three identities)

| Bucket | Who writes | IAM identity |
|--------|------------|--------------|
| `prod-catalog` | API (presign) | `mana-guruji-prod-api` + optional `any-user` read |
| `prod-kyc` | API only | `mana-guruji-prod-api` — **private** |
| `prod-pg-backups` | **pgBackRest on db primary** | **`mana-guruji-prod-pgbackrest`** — separate user |

Egress: **Service Gateway** to Object Storage (backups). **Manual IAM** — [`OCI_OBJECT_STORAGE_IAM.md`](./OCI_OBJECT_STORAGE_IAM.md) + [`OCI_PGBACKREST_BACKUP_IAM.md`](./OCI_PGBACKREST_BACKUP_IAM.md).

---

## 8. Network & security summary

| Layer | Mechanism |
|-------|-----------|
| **Segmentation** | app-private vs data-private; db/cache **no** public IP |
| **NSG** | app NSG + data NSG; matrix in [`OCI_PROD_NSG_MATRIX.md`](./OCI_PROD_NSG_MATRIX.md) |
| **LB → app** | VCN CIDR → app **:8000 / :3000** |
| **Deploy** | data → app **:22**, **:5000** |
| **Postgres** | **No** `0.0.0.0/0:5432` |
| **Ops** | OCI Bastion (preferred) |

**WAF:** manual attach to LB — [`WAF_EDGE_TRAFFIC.md`](./WAF_EDGE_TRAFFIC.md).

---

## 9. Cost guardrails (design locks)

| Item | Lock |
|------|------|
| LB | min = max = **10 Mbps** |
| DB volumes | **100 GB**, **10 VPUs** |
| Backup bucket | **lifecycle** required |
| Budget | Console alarm ~₹15k/mo (G-COST-1) |

---

## 10. Implementation map (docs → reality)

| Phase | Deliverable | Doc |
|-------|-------------|-----|
| 0 | Compartment, quota, budget, STG-GATE | [`OCI_COMPARTMENTS.md`](./OCI_COMPARTMENTS.md) |
| A | VCN, NSG, buckets | [`OCI_PROD_TERRAFORM.md`](./OCI_PROD_TERRAFORM.md) |
| B | IAM manual (app + pgBackRest) | IAM docs |
| C | 5 VMs + LB | Terraform phase B/C |
| D | etcd, Patroni, Redis Docker, Sentinel, HAProxy, PgBouncer | Runbook + `deploy/production/*` |
| E | Bootstrap + migrate 041 | Runbook §3.6 |
| F | cache-1 runner | [`PROD_RUNNER_CACHE1_INSTALL.md`](./PROD_RUNNER_CACHE1_INSTALL.md) |
| G | TLS, DNS, WAF | Manual |
| H | Go-no-go | [`MVP_GO_NO_GO_CHECKLIST.md`](./MVP_GO_NO_GO_CHECKLIST.md) |

**Staging lessons:** [`STAGING_TERRAFORM_LESSONS_FOR_PROD.md`](./STAGING_TERRAFORM_LESSONS_FOR_PROD.md)

---

## 11. Architecture confidence (honest)

| Question | Answer |
|----------|--------|
| Is the **design** coherent? | **Yes** — this doc ties fleet, NSG, CI, backups, Redis Docker |
| Is **OCI live**? | **No** — until Terraform + install |
| Is **automation complete**? | **No** — Ansible A1–A8 not all in repo; paths documented |
| **Single biggest execution risk** | Patroni + HAProxy health + pgBackRest IAM on first build |

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Initial crystal architecture SSOT |