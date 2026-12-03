# etcd + Patroni — why and how (production)

**Audience:** ops + IaC sign-off **P0-FD** / **P0-NSG**  
**Runbook host steps:** [`OCI_PROD_MANUAL_RUNBOOK.md`](./OCI_PROD_MANUAL_RUNBOOK.md) §3.2–3.4  
**Fleet placement:** [`infra/oci/fleet.launch.yaml`](../../infra/oci/fleet.launch.yaml) — etcd on **app-1**, **app-2**, **cache-1**

---

## Why etcd exists (one sentence)

**Patroni** coordinates PostgreSQL HA (leader election, failover). It needs a **small, consistent, quorum-based store** for cluster state — that store is **etcd**, not Postgres itself.

---

## Roles in our stack

| Component | What it does | Our hosts |
|-----------|----------------|-----------|
| **PostgreSQL 16** | Data | db-1, db-2 |
| **Patroni** | Runs PG, elects **one leader**, handles failover, exposes REST **:8008** | db-1, db-2 |
| **etcd** | Patroni DCS — “who is the leader?”, lock, config | app-1, app-2, cache-1 (**3 members = quorum**) |
| **HAProxy :5000** | App tier routes SQL to **current** primary | app-1, app-2 |
| **PgBouncer :6432** | Local pool on each app node → HAProxy | app-1, app-2 |

Without etcd, Patroni cannot agree which db node is primary after a failure → risk of **split brain** or stuck failover.

---

## Ports (NSG + firewall mental model)

| Port | Direction | Purpose |
|------|-----------|---------|
| **2379** | Client API | Patroni + `etcdctl` / health reads |
| **2380** | Peer (raft) | **Mandatory mesh** between all etcd members |
| **5432** | db ↔ db | Streaming replication (Patroni-managed) |
| **8008** | REST | Patroni REST API (health, `patronictl`) |

**Rule:** Any etcd member must reach **every other member** on **2380**. Patroni on db nodes must reach **all three** etcd endpoints on **2379**.

---

## Quorum and fault domains

We run **3 etcd nodes** across FDs (app-1 FD-2, app-2 FD-3, cache-1 FD-1) so **one FD loss** still leaves **2/3** votes (cluster stays writable).

**Do not** run 2-node etcd without a third witness — Patroni docs assume **odd** etcd count (3 or 5).

---

## Lifecycle (steady state)

```mermaid
sequenceDiagram
  participant DCS as etcd (3 nodes)
  participant P1 as Patroni db-1
  participant P2 as Patroni db-2
  participant HA as HAProxy app tier
  P1->>DCS: register / heartbeat (2379)
  P2->>DCS: register / heartbeat (2379)
  DCS-->>P1: leader lock (one winner)
  HA->>P1: health check :5432 / Patroni role
  Note over HA: Routes :5000 to primary only
```

---

## Acceptance after Ansible / manual install

| Check | Command / signal |
|-------|------------------|
| etcd health | `etcdctl endpoint health` — **3/3** OK |
| Patroni cluster | `patronictl list` — exactly **one** `Leader` |
| NSG evidence | [`OCI_PROD_NSG_MATRIX.md`](./OCI_PROD_NSG_MATRIX.md) row **ETCD-*** green |

---

## Common mistakes (avoid)

| Mistake | Consequence |
|---------|-------------|
| etcd on **only** db nodes | Couples DCS to the tier you are protecting |
| Missing **2380** peer rules | Intermittent quorum loss, flaky failover |
| Even number of etcd (2) | No majority on single partition |
| WAL archive only on cache-1 | **Wrong** — `archive_command` on **Patroni primary** (punch list) |

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Initial etcd/Patroni explainer for prod cutover |