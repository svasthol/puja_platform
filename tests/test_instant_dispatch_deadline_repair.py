"""Instant dispatch_deadline repair — no extension past slot (bug/instant-dispatch-slot-cap)."""
from __future__ import annotations

import datetime as dt
import zoneinfo

from app.services.dispatch_launch import (
    LaunchDispatchSettings,
    ensure_dispatch_windows,
    slot_datetime,
)
from app.workers.sweep import get_connection

CUSTOMER = "aaaaaaaa-0000-0000-0000-000000000001"
PUJA = "11111111-1111-1111-1111-111111111111"
ADDRESS = "dddddddd-0000-0000-0000-000000000001"
_TZ = zoneinfo.ZoneInfo("Asia/Kolkata")


def test_ensure_dispatch_windows_clamps_inflated_instant_deadline(uniq):
    """Legacy rows with deadline > slot are repaired on next dispatch touch."""
    conn = get_connection()
    bid = uniq.id()
    slot_date = uniq.date
    slot_time = "19:00:00"
    slot = slot_datetime(dt.date.fromisoformat(slot_date), dt.time(19, 0))
    pre_slot = slot - dt.timedelta(minutes=60)
    inflated = slot + dt.timedelta(hours=2)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO bookings (
                    id, user_id, puja_id, address_id, status_id, cancellation_policy_id,
                    scheduled_date, scheduled_time, duration_minutes, total_amount,
                    amount_due_online, amount_due_offline, payment_mode, paid_at,
                    dispatch_mode, booking_class, created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s,
                    (SELECT id FROM status_types WHERE domain='booking' AND code='requested'),
                    (SELECT id FROM cancellation_policies WHERE name='standard'),
                    %s, %s::time, 90, 2100, 2100, 0, 'full_online', now(), 'broadcast',
                    'instant', now(), now()
                )
                """,
                (bid, CUSTOMER, PUJA, ADDRESS, slot_date, slot_time),
            )
            cur.execute(
                """
                INSERT INTO booking_dispatch_state (
                    booking_id, dispatch_starts_at, dispatch_deadline, last_dispatched
                ) VALUES (%s, now(), %s, now())
                """,
                (bid, inflated),
            )
        conn.commit()

        settings = LaunchDispatchSettings()
        with conn.cursor() as cur:
            _start, deadline, *_rest = ensure_dispatch_windows(cur, bid, settings)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute(
                "SELECT dispatch_deadline FROM booking_dispatch_state WHERE booking_id = %s",
                (bid,),
            )
            stored = cur.fetchone()[0]

        assert abs((deadline - pre_slot).total_seconds()) < 2
        assert abs((stored - pre_slot).total_seconds()) < 2
    finally:
        conn.close()