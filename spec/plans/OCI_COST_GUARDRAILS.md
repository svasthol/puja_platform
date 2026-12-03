# OCI cost guardrails — zero surprise billing (production)

**Principle:** Treat every meter as **capped, monitored, and lifecycle-managed**. No unbounded resource may exist in prod without an explicit owner, ticket, and budget alert. Goal: **predictable ceiling** — avoid even **₹1** of unplanned spend where guardrails can prevent it.

**Region:** `ap-hyderabad-1` · **Compartment:** `mana-guruji-production` only (never mix staging egress/storage into prod billing confusion).

**Related:** [`OCI_COMPUTE_FLEET.md`](./OCI_COMPUTE_FLEET.md) · [`infra/oci/fleet.launch.yaml`](../../infra/oci/fleet.launch.yaml) · [`WAF_EDGE_TRAFFIC.md`](./WAF_EDGE_TRAFFIC.md) · [`OCI_OBJECT_STORAGE_IAM.md`](./OCI_OBJECT_STORAGE_IAM.md) · [`OCI_PROD_APPLY_SHEET.md`](./OCI_PROD_APPLY_SHEET.md)

**Last updated:** 2026-11-30

---

## 1. What actually bills (ordered by blow-up risk)

| Risk rank | Meter | Natural ceiling in our architecture? | If wrong / attacked |
|-----------|-------|--------------------------------------|---------------------|
| **P0** | **Public internet egress** | MVP stays **≪ 10 TB/mo** if design rules hold | **Unbounded** — loops, scraping, DDoS, serving media from compute |
| **P1** | **Flexible LB bandwidth shape (max Mbps)** | **Capped at 10** in `fleet.launch.yaml` | Raising max to **8000 Mbps** → sustained load ≈ **₹50k+/mo** |
| **P2** | **Object Storage (Standard)** — backups, WAL dumps | Needs **lifecycle** | pg-backups + catalog mistakes → **TB creep** ≈ **₹5k/mo** at ~2 TB |
| **P3** | **Block volume performance (VPUs)** | Pin **10 VPUs** on db data volumes | Fat-finger **120 VPU UHP** → **~12×** performance line |
| **P4** | **WAF requests** | **≪ 10M/mo** at MVP (see `WAF_EDGE_TRAFFIC.md`) | DDoS → WAF $ rises but **usually cheaper than uncapped egress** |
| **P5** | **Logging / monitoring ingest** | 5 nodes, structured logs | Minor unless debug flood or full HTTP body logging |

**Paid fleet note:** Production **5× A1** (9 OCPU / 54 GB) is **Pay-As-You-Go** — not covered by Always Free compute. Guardrails below are about **variable meters** (egress, LB max, storage growth), not denying that baseline compute exists.

---

## 2. Egress — the real blow-up risk

### OCI policy (verify on official price list at cutover)

| Item | Value |
|------|--------|
| **Free allowance** | **First 10 TB/month** public internet egress per tenancy (commercial regions) |
| **Overage (Asia Pacific origin, typical India users)** | Order of **~$0.025/GB** (~**₹2.1/GB** at ~₹84/USD) — **not** the $0.0085/GB line (that tier is often cited for **North America destination** on comparison tables) |
| **Intra-region** | **$0** (app ↔ Object Storage via **Service Gateway** must be used for backup upload — no public internet egress) |

**MVP will not naturally hit 10 TB.** Hitting 20–250 TB means **misconfiguration, exfiltration, attack, or wrong file delivery path**.

### Illustrative overage table (APAC ~$0.025/GB — adjust from Console before go-live)

| Monthly egress | Billable after 10 TB free | Approx. USD | Approx. INR |
|----------------|---------------------------|-------------|-------------|
| ≤ 10 TB (healthy MVP) | 0 | $0 | ₹0 |
| 20 TB | 10 TB | ~$256 | ~₹21,500 |
| 50 TB | 40 TB | ~$1,024 | ~₹86,000 |
| 100 TB | 90 TB | ~$2,304 | ~₹1.93L |

Use **OCI Cost Analysis** for exact rupee quotes; this table is for **risk magnitude**, not invoicing.

### Architectural rules (eliminate egress mistakes)

| Rule | Implementation |
|------|----------------|
| **Never serve catalog/KYC bytes from uvicorn** | Catalog = **`S3_CATALOG_PUBLIC_URL`** (Object Storage + public read on catalog bucket only). KYC = **presigned URLs** only. |
| **No large payloads on hot paths** | Admin catalog upload = presign PUT; API does not proxy file bodies. |
| **Backups to Object Storage via Service Gateway** | pgBackRest → `mana-guruji-prod-pg-backups`; route via **SGW**, not NAT+public internet. |
| **No debug echo / trace bodies in prod** | `DEBUG=false`; no OpenAPI/static dumps through LB. |
| **Workers must not HTTP-loop** | Celery tasks idempotent; no task that GETs public API in a tight loop (code review gate). |
| **Rate limits** | App OTP limits + WAF edge (see §6) to cut scraping toll on egress + SMS. |

---

## 3. Flexible Load Balancer — lock the max bandwidth

**SSOT:** `fleet.launch.yaml` → `load_balancer.shape_min_mbps` and `shape_max_mbps` both **10**.

| Do | Do not |
|----|--------|
| Keep **min=max=10 Mbps** for MVP / festival unless **written change ticket** | Leave max at **8000 Mbps** “for headroom” |
| If festival needs headroom: raise max to **100–200 Mbps** only, with **budget alert** | Scale LB bandwidth before measuring app CPU |

**Terraform / Console checklist:** After apply, **verify in Console** that maximum bandwidth = **10 Mbps** (documentation screenshots in ops runbook).

---

## 4. Object Storage — lifecycle (mandatory before prod data)

| Bucket | Policy |
|--------|--------|
| `mana-guruji-prod-pg-backups` | Retention: e.g. **14–30 daily** + **90d** weekly; **delete** older; optional **Archive** tier after N days |
| `mana-guruji-prod-kyc` | No public access; lifecycle per `KYC_RETENTION_DAYS` + legal hold process |
| `mana-guruji-prod-catalog` | Public **read** on objects only (IAM); no backup-style growth |

**Anti-pattern:** Unbounded WAL/pg_dump copies to Standard tier without expiration → **₹ thousands/mo** at ~2 TB.

**Gate:** `OCI_PROD_APPLY_SHEET.md` Phase 3 — lifecycle rules exist **before** first pgBackRest full backup.

---

## 5. Block storage — pin DB volume performance

**SSOT:** `fleet.launch.yaml` — db data volumes **100 GB**, **balanced, 10 VPUs**.

| Do | Do not |
|----|--------|
| Terraform variable default `vpus_per_gb = 10` (or OCI equivalent balanced) | “Upgrade to UHP” without load test evidence |
| Review **every** `terraform plan` for volume performance changes | Click “Ultra high performance” in Console |

---

## 6. WAF + API rate limiting (cost and egress shield)

See [`WAF_EDGE_TRAFFIC.md`](./WAF_EDGE_TRAFFIC.md).

| Control | Cost effect |
|---------|-------------|
| WAF on Flexible LB (manual) | First instance + **10M req/mo free**; blocks megascrape before egress |
| Allowlist webhooks + WS | Avoid false blocks **and** retry storms |
| Rate limit OTP + anonymous `GET /v1/pujas` | Cuts abuse-driven egress + SMS fraud |
| **Do not** enable Bot Management until needed | Raises per-request WAF price |

At MVP traffic (~3–9M API req/mo realistic), WAF **request overage ≈ ₹0**.

---

## 7. Mandatory controls (make worst case hard)

These four are **P0 before STG-GATE → prod cut**:

| # | Control | Owner | Cost to enable |
|---|---------|-------|----------------|
| **G-COST-1** | **OCI Budget** on tenancy or prod compartment — alert at **₹15,000/mo** (adjust after baseline quote) + email/Slack | Finance + ops | Free |
| **G-COST-2** | **LB max bandwidth = 10 Mbps** (locked in IaC + Console verify) | Infra | Free |
| **G-COST-3** | **Object Storage lifecycle** on backup (+ optional archive) | Ops | Free |
| **G-COST-4** | **WAF** detection → enforce + webhook allowlists | Ops (manual) | Within free tier at MVP |

### Optional but recommended (P1)

| Control | Purpose |
|---------|---------|
| **Usage/Cost alert** at 50% and 80% of budget | Early warning |
| **VNIC egress / LB metrics alarms** | Spike detection |
| **Compartment quota** on block storage GB | Cap accidental volumes |
| **Admin UI behind CIDR or separate low-traffic host rule** | Reduce scrape surface |
| **OCI Cloud Guard** (if licensed) or minimal custom alarms | Anomaly detection |

---

## 8. Scenario table — realistic vs disaster (planning only)

| Scenario | What happened | ~₹/month (order of magnitude) | Prevention |
|----------|---------------|-------------------------------|------------|
| **Healthy MVP** | 5-node PAYG + 10 Mbps LB + <10 TB egress + lifecycle | **Baseline compute** + **~₹0** variable | Follow this doc |
| **Bad-but-normal** | 5× API traffic, backups grown, logging verbose | **₹15k–25k** total stack | Budget alert + lifecycle |
| **Misconfig** | 50 TB egress, LB max raised, storage creep | **₹80k–1.2L** variable | G-COST-1..4 |
| **Sustained DDoS, nothing capped** | LB max 8 Gbps + egress + WAF | **₹2L–5L+** | WAF + LB cap + OCI support |

**Worst case becomes “impossible” only when all four G-COST controls are live** — not from architecture diagrams alone.

---

## 9. Build / deploy checklist (copy for prod cut)

- [ ] Budget **G-COST-1** created; alert recipients tested
- [ ] Flexible LB **min=max=10 Mbps** in Terraform + Console screenshot
- [ ] **Service Gateway** route for Object Storage (backups not via NAT egress)
- [ ] Catalog traffic = Object Storage URL, not API file proxy
- [ ] Backup bucket lifecycle **G-COST-3** applied
- [ ] DB volumes **10 VPUs** in Terraform plan output reviewed
- [ ] WAF **G-COST-4** in detection; webhook/WS allowlisted
- [ ] `measure_api_request_load.py` + first-week **LB/WAF metrics** review (`WAF_EDGE_TRAFFIC.md`)
- [ ] No second WAF policy / no duplicate LB “for testing” in prod compartment

---

## 10. Agent / engineer rules

1. **Any PR** that touches `shape_max_mbps`, volume VPUs, or public bucket ACLs must cite this doc + ticket ID.
2. **Never** add nginx/API routes that **stream** catalog or KYC binaries.
3. **Never** point Flutter image CDN at `https://api.../static` for catalog assets.
4. Staging uses **`mana-guruji-staging`** compartment — **separate budget** optional but recommended to catch staging egress mistakes before prod patterns copy over.

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Initial guardrails: egress, LB cap, storage lifecycle, VPUs, WAF, G-COST-1..4, scenario table |