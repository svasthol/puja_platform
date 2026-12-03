#!/usr/bin/env python3
"""
Measure HTTP /v1 request counts for:
  1) Backend E2E booking script (instrumented httpx — same steps as dev_booking_flow_e2e.py)
  2) Flutter-shaped one booking (checkout + poll intervals from mobile source)
  3) Daily load model: N online pujaris + M active customers (honest assumptions printed)

Usage (repo root, venv, DATABASE_URL + REDIS_URL + Razorpay test keys):
  python scripts/measure_api_request_load.py
  python scripts/measure_api_request_load.py --skip-live-e2e

SSOT write-up: spec/plans/WAF_EDGE_TRAFFIC.md
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import hmac
import json
import random
import sys
import uuid
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from unittest.mock import patch

from dotenv import load_dotenv

load_dotenv()

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# --- Mobile timers (SSOT: mana_guruji_mobile/lib) ---
PARTNER_HEARTBEAT_SEC = 30
PARTNER_OFFERS_POLL_SEC = 20
CUSTOMER_DETAIL_POLL_REQUESTED_SEC = 5
CUSTOMER_DETAIL_POLL_OTHER_SEC = 30
CUSTOMER_BOOKINGS_LIST_POLL_SEC = 8
CHECKOUT_PAYMENT_POLL_SEC = 2
CHECKOUT_PAYMENT_POLL_MAX_SEC = 45

CUSTOMER_PHONE = "+919111111101"
PUJARI_PHONE = "+919111111102"
DEV_OTP = 515151
CUSTOMER_USER = "e1111111-1111-1111-1111-111111111101"
PUJARI_USER = "e2222222-2222-2222-2222-222222222222"
PUJARI_ID = "e3333333-3333-3333-3333-333333333333"
PUJA_ID = "e4444444-4444-4444-4444-444444444444"
ADDRESS_ID = "e5555555-5555-5555-5555-555555555555"
LAT, LON = 17.385044, 78.486671


@dataclass
class RequestLog:
    counts: Counter[str] = field(default_factory=Counter)
    total: int = 0

    def record(self, method: str, path: str) -> None:
        # Strip query for grouping
        base = path.split("?", 1)[0]
        key = f"{method.upper()} {base}"
        self.counts[key] += 1
        self.total += 1


async def bootstrap_db() -> None:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.core.config import get_settings

    engine = create_async_engine(str(get_settings().DATABASE_URL))
    async with engine.begin() as conn:
        await conn.execute(text("""
            INSERT INTO cancellation_policies (name, refund_pct_before_24h, refund_pct_after_24h)
            VALUES ('standard', 100, 50) ON CONFLICT (name) DO NOTHING;
        """))
        await conn.execute(text("""
            INSERT INTO puja_categories (name) VALUES ('E2E Category')
            ON CONFLICT (name) DO NOTHING;
        """))
        await conn.execute(text("""
            INSERT INTO pujas (id, category_id, name, default_price, duration_minutes, is_active)
            VALUES (:pid, (SELECT id FROM puja_categories WHERE name='E2E Category'),
                    'E2E Satyanarayana Puja', 2100.00, 90, true)
            ON CONFLICT (id) DO NOTHING;
        """), {"pid": PUJA_ID})
        for uid, phone, name in [
            (CUSTOMER_USER, CUSTOMER_PHONE, "E2E Customer"),
            (PUJARI_USER, PUJARI_PHONE, "E2E Pujari"),
        ]:
            await conn.execute(text(
                "INSERT INTO users (id, full_name, phone, is_active) "
                "VALUES (:id, :name, :phone, true) "
                "ON CONFLICT (phone) DO UPDATE SET full_name = EXCLUDED.full_name"
            ), {"id": uid, "name": name, "phone": phone})
        customer_id = (
            await conn.execute(text("SELECT id FROM users WHERE phone = :p"), {"p": CUSTOMER_PHONE})
        ).scalar_one()
        pujari_user_id = (
            await conn.execute(text("SELECT id FROM users WHERE phone = :p"), {"p": PUJARI_PHONE})
        ).scalar_one()
        await conn.execute(text("""
            INSERT INTO pujaris (id, user_id, verification_status)
            VALUES (:pj, :uid, 'verified')
            ON CONFLICT (id) DO UPDATE SET user_id = EXCLUDED.user_id
        """), {"pj": PUJARI_ID, "uid": str(pujari_user_id)})
        await conn.execute(text("""
            INSERT INTO service_areas (city, zone_name, is_active)
            VALUES ('Hyderabad', 'E2E Zone', true)
            ON CONFLICT (city, zone_name) DO NOTHING;
        """))
        sa_id = (
            await conn.execute(
                text("SELECT id FROM service_areas WHERE city='Hyderabad' AND zone_name='E2E Zone'")
            )
        ).scalar_one()
        await conn.execute(text("""
            INSERT INTO addresses (id, user_id, line1, city, latitude, longitude, geom, service_area_id)
            VALUES (:aid, :uid, 'E2E Street', 'Hyderabad', :lat, :lon,
                    ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography, :said)
            ON CONFLICT (id) DO UPDATE SET user_id = EXCLUDED.user_id, geom = EXCLUDED.geom,
                service_area_id = EXCLUDED.service_area_id
        """), {"aid": ADDRESS_ID, "uid": str(customer_id), "lat": LAT, "lon": LON, "said": sa_id})
        await conn.execute(text("""
            INSERT INTO pujari_service_areas (pujari_id, service_area_id)
            VALUES (:pj, :sid) ON CONFLICT DO NOTHING;
        """), {"pj": PUJARI_ID, "sid": sa_id})
        await conn.execute(text("""
            INSERT INTO pujari_live_location (pujari_id, latitude, longitude, geom, updated_at)
            VALUES (:pj, :lat, :lon, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography, now())
            ON CONFLICT (pujari_id) DO UPDATE SET
                latitude = EXCLUDED.latitude, longitude = EXCLUDED.longitude,
                geom = EXCLUDED.geom, updated_at = now()
        """), {"pj": PUJARI_ID, "lat": LAT, "lon": LON})
    await engine.dispose()


def set_pujari_presence() -> None:
    import redis as redis_lib

    from app.core.config import get_settings

    r = redis_lib.from_url(str(get_settings().REDIS_URL), socket_connect_timeout=5)
    r.ping()
    r.set(f"presence:{PUJARI_ID}", "1", ex=90)


def sign_webhook(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


async def auth_token(client, log: RequestLog, phone: str, app_context: str) -> str:
    with patch("app.api.v1.endpoints.auth.secrets.randbelow", return_value=DEV_OTP):
        r = await client.post("/v1/auth/otp/request", json={"phone": phone})
        log.record("POST", "/v1/auth/otp/request")
        assert r.status_code == 202, r.text
    r = await client.post(
        "/v1/auth/otp/verify",
        json={"phone": phone, "otp": f"{DEV_OTP:06d}", "app_context": app_context},
    )
    log.record("POST", "/v1/auth/otp/verify")
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


async def run_instrumented_e2e() -> RequestLog | None:
    from httpx import ASGITransport, AsyncClient

    from app.core.config import get_settings
    from app.main import app
    from app.workers.dispatch import broadcast_booking

    settings = get_settings()
    if not settings.RAZORPAY_KEY_ID or not settings.RAZORPAY_KEY_SECRET:
        print("SKIP live E2E: RAZORPAY_KEY_ID/SECRET missing")
        return None
    if not settings.RAZORPAY_WEBHOOK_SECRET:
        print("SKIP live E2E: RAZORPAY_WEBHOOK_SECRET missing")
        return None

    await bootstrap_db()
    set_pujari_presence()

    def _fake_razorpay_order(**_kwargs):  # noqa: ANN003
        return {"id": f"order_e2e_{uuid.uuid4().hex[:10]}"}

    log = RequestLog()
    transport = ASGITransport(app=app)

    import app.services.razorpay_client as razorpay_client

    with patch.object(razorpay_client, "create_order", _fake_razorpay_order):
        await _run_client_flow(log, transport, settings)
    return log


async def _run_client_flow(log: RequestLog, transport, settings) -> None:
    from httpx import AsyncClient

    from app.workers.dispatch import broadcast_booking

    async with AsyncClient(transport=transport, base_url="http://dev") as client:
        customer_token = await auth_token(client, log, CUSTOMER_PHONE, "customer")
        ch = {"Authorization": f"Bearer {customer_token}"}

        slot_date = dt.date(2036, 6, 15) + dt.timedelta(days=random.randint(0, 200))
        slot_time = dt.time(10, 30)

        hold = await client.post(
            "/v1/slot-holds",
            headers=ch,
            json={"date": slot_date.isoformat(), "time": slot_time.isoformat()},
        )
        log.record("POST", "/v1/slot-holds")
        assert hold.status_code == 201, hold.text
        hold_id = hold.json()["hold_id"]

        booking = await client.post(
            "/v1/bookings",
            headers=ch,
            json={
                "hold_id": hold_id,
                "puja_id": PUJA_ID,
                "address_id": ADDRESS_ID,
                "payment_mode": "booking_fee",
            },
        )
        log.record("POST", "/v1/bookings")
        assert booking.status_code == 201, booking.text
        b = booking.json()
        booking_id = b["booking_id"]
        amount_paise = int(Decimal(str(b["amount_due_online"])) * 100)

        pay_id = f"pay_e2e_{uuid.uuid4().hex[:12]}"
        webhook_body = {
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": pay_id,
                        "amount": amount_paise,
                        "currency": "INR",
                        "notes": {"booking_id": booking_id},
                    }
                }
            },
        }
        raw = json.dumps(webhook_body, separators=(",", ":")).encode()
        sig = sign_webhook(raw, settings.RAZORPAY_WEBHOOK_SECRET)
        wh = await client.post(
            "/v1/webhooks/razorpay",
            content=raw,
            headers={"Content-Type": "application/json", "X-Razorpay-Signature": sig},
        )
        log.record("POST", "/v1/webhooks/razorpay")
        assert wh.status_code == 200, wh.text

        set_pujari_presence()
        broadcast_booking(booking_id)

        pujari_token = await auth_token(client, log, PUJARI_PHONE, "pujari")
        ph = {"Authorization": f"Bearer {pujari_token}"}
        offers = await client.get("/v1/offers", headers=ph)
        log.record("GET", "/v1/offers")
        assert offers.status_code == 200, offers.text
        offer_list = offers.json().get("offers", [])
        if not offer_list:
            return log
        assignment_id = offer_list[0]["assignment_id"]
        accept = await client.post(f"/v1/offers/{assignment_id}/accept", headers=ph)
        log.record("POST", f"/v1/offers/{assignment_id}/accept")
        status = await client.get(f"/v1/bookings/{booking_id}", headers=ch)
        log.record("GET", f"/v1/bookings/{booking_id}")


def flutter_shaped_one_booking(
    *,
    webhook_latency_sec: float = 3.0,
    dispatch_to_accept_sec: float = 45.0,
) -> dict[str, int]:
    """API calls if customer uses Flutter checkout + one partner online on Offers tab."""
    # Customer (minimal happy path — already logged in, address exists)
    customer = {
        "POST /v1/slot-holds": 1,
        "GET /v1/checkout/quote": 1,
        "POST /v1/bookings": 1,
    }
  # payment confirm screen: poll GET booking every 2s until status != payment_pending
    payment_polls = max(1, int(webhook_latency_sec / CHECKOUT_PAYMENT_POLL_SEC) + 1)
    customer["GET /v1/bookings/{id}"] = payment_polls

    # Customer opens booking detail while status=requested (finding pujari)
    requested_polls = max(1, int(dispatch_to_accept_sec / CUSTOMER_DETAIL_POLL_REQUESTED_SEC))
    customer["GET /v1/bookings/{id}/status (light)"] = requested_polls

    # Partner: go online + accept (not counted in background below)
    partner_transactional = {
        "PUT /v1/me/heartbeat (go online)": 1,
        "GET /v1/offers (manual refresh on accept)": 1,
        "POST /v1/offers/{id}/accept": 1,
    }

    totals = {
        "customer_checkout_and_track": sum(customer.values()),
        "partner_accept_transactional": sum(partner_transactional.values()),
        "razorpay_webhook_server": 1,
    }
    totals["one_booking_total_http_api"] = (
        sum(customer.values()) + sum(partner_transactional.values()) + 1
    )
    totals["_detail"] = {"customer": customer, "partner": partner_transactional}
    return totals


def partner_background_per_hour_online() -> dict[str, float]:
    hb = 3600 / PARTNER_HEARTBEAT_SEC
    offers = 3600 / PARTNER_OFFERS_POLL_SEC
    return {
        "PUT /v1/me/heartbeat per hour": hb,
        "GET /v1/offers per hour (20s poll, Offers tab)": offers,
        "total per partner per hour online": hb + offers,
    }


def day_model(
    *,
    pujaris_online_avg: int,
    hours_online_per_pujari: float,
    customers_active: int,
    customer_minutes_in_app: float,
    fraction_on_booking_detail_requested: float,
    booking_completes: int,
) -> dict[str, float | int]:
    per_partner_hour = partner_background_per_hour_online()["total per partner per hour online"]
    partner_bg = pujaris_online_avg * hours_online_per_pujari * per_partner_hour

    # Customers on bookings list with active dispatch poll every 8s
    customer_list_hours = (customers_active * customer_minutes_in_app) / 60.0
    # Rough: 30% of app time on list with active booking
    list_poll_fraction = 0.3
    list_polls = customer_list_hours * list_poll_fraction * (3600 / CUSTOMER_BOOKINGS_LIST_POLL_SEC)

    # Detail requested window: only fraction of customers, avg 3 min each at 5s
    detail_users = customers_active * fraction_on_booking_detail_requested
    detail_polls = detail_users * (180 / CUSTOMER_DETAIL_POLL_REQUESTED_SEC)

    booking_flow = booking_completes * flutter_shaped_one_booking()["one_booking_total_http_api"]

    total = int(partner_bg + list_polls + detail_polls + booking_flow)
    return {
        "partner_background_polls": int(partner_bg),
        "customer_bookings_list_polls": int(list_polls),
        "customer_detail_requested_polls": int(detail_polls),
        "completed_booking_flows_api": int(booking_flow),
        "estimated_api_requests_day": total,
        "estimated_api_requests_month_30d": total * 30,
        "avg_requests_per_second_if_spread_24h": round(total / 86400, 3),
    }


def print_report(log: RequestLog | None) -> None:
    print("=" * 72)
    print("1) MEASURED backend E2E (httpx through FastAPI — no Flutter)")
    if log is None:
        print("   (not run)")
    else:
        print(f"   Total HTTP calls: {log.total}")
        for path, n in sorted(log.counts.items()):
            print(f"     {n:4d}  {path}")

    print()
    print("2) FLUTTER-SHAPED one booking (code intervals + typical timings)")
    fb = flutter_shaped_one_booking(webhook_latency_sec=3.0, dispatch_to_accept_sec=45.0)
    print(f"   Total API requests (customer + partner + webhook): {fb['one_booking_total_http_api']}")
    for k, v in fb["_detail"]["customer"].items():
        print(f"     customer  {v:3d}  {k}")
    for k, v in fb["_detail"]["partner"].items():
        print(f"     partner   {v:3d}  {k}")
    print(f"     server    1   POST /v1/webhooks/razorpay")
    print("   Notes:")
    print("   - Does NOT include catalog browse, OTP login, FCM, or Razorpay SDK traffic.")
    print("   - Partner background heartbeat+offers poll NOT included (only accept path).")

    print()
    print("3) PARTNER background while online (per partner, from Dart timers)")
    bg = partner_background_per_hour_online()
    for k, v in bg.items():
        print(f"   {k}: {v:.1f}")

    print()
    print("4) DAY SCENARIOS (honest assumptions — not all users poll 24/7)")
    scenarios = [
        ("A: 50 pujaris online 8h, 0 customer polls", dict(
            pujaris_online_avg=50, hours_online_per_pujari=8, customers_active=0,
            customer_minutes_in_app=0, fraction_on_booking_detail_requested=0, booking_completes=0)),
        ("B: 50 pujaris online 8h + 100 customers (20 min/app, 10% in finding-pujari)", dict(
            pujaris_online_avg=50, hours_online_per_pujari=8, customers_active=100,
            customer_minutes_in_app=20, fraction_on_booking_detail_requested=0.10, booking_completes=0)),
        ("C: Same as B + 30 completed bookings", dict(
            pujaris_online_avg=50, hours_online_per_pujari=8, customers_active=100,
            customer_minutes_in_app=20, fraction_on_booking_detail_requested=0.10, booking_completes=30)),
        ("D: 100 pujaris online 10h + 100 customers (same as B)", dict(
            pujaris_online_avg=100, hours_online_per_pujari=10, customers_active=100,
            customer_minutes_in_app=20, fraction_on_booking_detail_requested=0.10, booking_completes=30)),
        ("E: Worst-case stress (NOT typical): 50 pujaris 24h full poll + 100 customers 24h on list", dict(
            pujaris_online_avg=50, hours_online_per_pujari=24, customers_active=100,
            customer_minutes_in_app=1440, fraction_on_booking_detail_requested=0.5, booking_completes=100)),
    ]
    for title, kwargs in scenarios:
        m = day_model(**kwargs)
        print(f"   {title}")
        print(f"     partner background:     {m['partner_background_polls']:,}")
        print(f"     customer list polls:    {m['customer_bookings_list_polls']:,}")
        print(f"     customer detail polls:  {m['customer_detail_requested_polls']:,}")
        print(f"     booking flow APIs:      {m['completed_booking_flows_api']:,}")
        print(f"     TOTAL day:              {m['estimated_api_requests_day']:,}")
        print(f"     TOTAL month (30d):      {m['estimated_api_requests_month_30d']:,}")
        print(f"     avg req/s if 24h spread:  {m['avg_requests_per_second_if_spread_24h']}")
        waf_overage_usd = max(0, m["estimated_api_requests_month_30d"] - 10_000_000) / 1_000_000 * 0.60
        print(f"     WAF request $ (over 10M/mo): ~${waf_overage_usd:.2f}/mo")
        print()


async def amain(skip_live: bool) -> int:
    log = None
    if not skip_live:
        try:
            log = await run_instrumented_e2e()
        except Exception as exc:
            print(f"Live E2E failed: {exc}")
            print("Continuing with Flutter model + day scenarios only.\n")
    print_report(log)
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--skip-live-e2e", action="store_true")
    return asyncio.run(amain(p.parse_args().skip_live_e2e))


if __name__ == "__main__":
    raise SystemExit(main())