# WAF + edge API request volume (production planning)

**Purpose:** Single note for **OCI WAF** (manual configuration by ops) and **honest monthly HTTP request estimates** for the Flexible Load Balancer + WAF billing meter.  
**Related:** [`OCI_COMPUTE_FLEET.md`](./OCI_COMPUTE_FLEET.md) (Flexible LB) · [`OCI_COST_GUARDRAILS.md`](./OCI_COST_GUARDRAILS.md) (egress + LB cap + budgets) · [`STAGING_CONFIG_ROLLOUT.md`](./STAGING_CONFIG_ROLLOUT.md) (edge policy) · [`MVP_GO_NO_GO_CHECKLIST.md`](./MVP_GO_NO_GO_CHECKLIST.md)  
**Re-measure:** `python scripts/measure_api_request_load.py` (needs reachable `REDIS_URL` + DB for live E2E section)

**Last updated:** 2026-11-30

---

## WAF — scope and who configures it

| Item | Decision |
|------|----------|
| **Product** | OCI **Web Application Firewall** attached to the **Flexible Load Balancer (L7)** — not compatible with Network LB or TCP-only listeners |
| **Who builds it** | **Manual** in OCI Console (or CLI) by ops — **not** in Terraform/Ansible in MVP cut |
| **When** | After prod TLS works on the Flexible LB (`OCI_PROD_APPLY_SHEET.md` Phase 7). Treat as **P1 hardening**, not MVP blocker |
| **Rollout** | Start policy in **detection/monitor** → enforce after webhook + WS + OTP + booking flows are clean |

### Cost (Oracle public pricing — non-Government tenancy, 2026)

| Meter | Allowance | Overage |
|-------|-----------|---------|
| **WAF instance** (one active policy enforcement) | **First instance free** | ~**$5/month** per additional instance |
| **WAF requests** | **First 10M requests/month free** | **$0.60 per 1M** requests |
| Bot Management | — | Higher per-request rate (enable only deliberately) |

Flexible LB **10 Mbps** shape remains on the separate Always Free LB allowance (not the same meter as WAF requests).

### Must not break production (allowlist / tune)

| Path / behaviour | Rule |
|------------------|------|
| `POST /v1/webhooks/razorpay` | **Allow** — no aggressive challenge/rate-limit; app verifies signature |
| Setu / KYC callback (`KYC_REDIRECT_URL` path) | **Allow** |
| `GET` upgrade on `/v1/ws/bookings/...` | **Allow** WebSocket upgrade |
| `POST /v1/auth/otp/*` | Rate-limit **above** app limits (`OTP_RATE_LIMIT_PER_HOUR`, cooldown in `app/core/config.py`) |
| Optional | Admin host `admin.*` → office/VPN CIDR allowlist |

WAF rule order on OCI: **Access Control → Rate Limiting → Protection**.

---

## Where request volume actually comes from (mobile SSOT)

Polling intervals are **not** the old doc worst-case “3–5s partner poll”. **Authoritative: Flutter code** (`mana_guruji_mobile`).

| Client | Endpoint | Interval | When active |
|--------|----------|----------|-------------|
| Partner | `PUT /v1/me/heartbeat` | **30s** | On duty (`duty_controller.dart`) |
| Partner | `GET /v1/offers` | **20s** | On duty — starts with go-online, not only Offers tab (`offers_controller.dart`) |
| Customer | `GET /v1/bookings` (list) | **8s** | Bookings list while `hasActiveDispatch` |
| Customer | `GET /v1/bookings/{id}` or light status | **5s** if `requested`, else **30s** | Booking detail open |
| Customer | `GET /v1/bookings/{id}` | **2s** | Checkout confirming screen until webhook (max ~45s) |

FCM is primary for instant offers; poll is the safety net. Razorpay SDK traffic does not hit your API (except webhook).

### Per partner per hour **on duty**

| | req/hour |
|---|--------:|
| Heartbeat | 120 |
| Offers poll | 180 |
| **Total** | **300** |

---

## One booking — API request count (order of magnitude)

| Scope | Count | Notes |
|-------|------:|-------|
| Backend script only (`scripts/dev_booking_flow_e2e.py`) | **~10** | OTP×2 + hold + book + webhook + pujari OTP×2 + offers + accept + GET booking |
| Flutter-shaped (typical: 3s webhook, 45s on detail in `requested`) | **~18** | Includes checkout quote/hold/create + payment polls + detail status polls + partner accept path + webhook |
| Flutter minimum (user leaves after pay confirm) | **~9–10** | Drops most detail polls |

Does **not** include OTP login, catalog browse, or `GET /v1/app-config`.

---

## Monthly volume scenarios (MVP Hyderabad)

Assumptions for “realistic day” rows:

- Pujaris **on duty** (not every registered pujari): **8h/day** (50 or 100).
- Customers: **100/day** in app ~**20 min**, **10%** on booking detail in `requested` (5s poll).
- **30 bookings/day** completed (adds ~18 API calls each in Flutter-shaped model).

| Scenario | Approx. API req/day | Approx. req/month (30d) | WAF request $ (over 10M/mo) |
|----------|--------------------:|------------------------:|----------------------------:|
| 50 pujaris on duty 8h, no customer activity | 120,000 | 3.6M | $0 |
| 50 pujaris 8h + 100 customers (no bookings) | 125,000 | 3.75M | $0 |
| 50 pujaris + 100 customers + 30 bookings/day | 125,400 | 3.76M | $0 |
| **100 pujaris 10h** + 100 customers + 30 bookings/day | 305,400 | **9.16M** | **$0** (still under 10M free) |
| **Stress fantasy:** 50 pujaris 24h poll + 100 customers 24h list poll | 688,000 | 20.6M | **~$6/mo** overage |

**Peak vs average:** 50 pujaris × 8h ≈ **~4.2 req/s** during duty hours (partner background only). Spread across 24h calendar ≈ **~1.4 req/s** — WAF/LB are not stressed at this scale.

**Takeaway:** At launch scale, **partner on-duty polling dominates** volume; customer traffic is smaller. WAF **request cost is negligible** unless partners stay online 24/7 at high count **and** customers poll aggressively 24/7. The bigger planning concern is **app + Redis/DB capacity**, not WAF dollars.

---

## Ops checklist (manual WAF attach)

1. Flexible LB HTTPS listener live; `GET https://api.<domain>/health` OK.
2. Create regional WAF policy in `ap-hyderabad-1`; attach to prod Flexible LB.
3. OWASP managed ruleset + optional OTP rate rule + optional admin CIDR rule.
4. Allowlist webhook + WS paths (see above).
5. Detection mode → watch 24–48h → enforcement.
6. Re-run `scripts/measure_api_request_load.py` and spot-check OCI WAF metrics vs table above after first week of prod traffic.

---

## Change log

| Date | Change |
|------|--------|
| 2026-11-30 | Initial note: Flexible LB WAF manual config, pricing, mobile poll SSOT, monthly scenarios, `measure_api_request_load.py` |