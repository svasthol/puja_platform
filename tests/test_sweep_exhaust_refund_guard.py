"""Sweep exhaust + refund guards (mg_freshtest / live Postgres)."""
from __future__ import annotations

import uuid
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.core.dependencies import Principal
from app.services.admin_refund import create_refund_override
from app.workers.dispatch import exhaust_booking_no_pujari
from app.workers.sweep import (
    exhaust_past_dispatch_deadline,
    get_connection,
    release_expired_slot_holds,
    run_sweep,
)
from app.workers.sweep_heartbeat import SWEEP_WORKER_NAME, record_worker_heartbeat

CUSTOMER = "aaaaaaaa-0000-0000-0000-000000000001"
PUJA = "11111111-1111-1111-1111-111111111111"
ADDRESS = "dddddddd-0000-0000-0000-000000000001"
FEE = Decimal("61.00")


def _migration_025(cur) -> bool:
    cur.execute(
        """
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'bookings'
          AND column_name = 'booking_fee'
        """
    )
    return cur.fetchone() is not None


def _insert_requested_fee_booking(
    cur, bid: str, uniq_date, *, slot_time: str = "10:00:00"
) -> None:
    cur.execute(
        """
        INSERT INTO bookings (
            id, user_id, puja_id, address_id, status_id, cancellation_policy_id,
            scheduled_date, scheduled_time, duration_minutes, total_amount,
            amount_due_online, amount_due_offline, booking_fee, payment_mode, paid_at,
            dispatch_mode, booking_class, created_at, updated_at
        ) VALUES (
            %s, %s, %s, %s,
            (SELECT id FROM status_types WHERE domain='booking' AND code='requested'),
            (SELECT id FROM cancellation_policies WHERE name='standard'),
            %s, %s::time, 90, 2100, 0, 2100, 61, 'booking_fee', now(),
            'broadcast', 'advance', now(), now()
        )
        """,
        (bid, CUSTOMER, PUJA, ADDRESS, uniq_date, slot_time),
    )


def _insert_payment(cur, bid: str, *, amount: int = 61) -> str:
    cur.execute(
        """
        INSERT INTO payments (
            id, booking_id, amount, idempotency_key, gateway_txn_id, status, created_at
        ) VALUES (gen_random_uuid(), %s, %s, %s, %s, 'success', now())
        RETURNING id
        """,
        (bid, amount, f"idem_{bid}", f"pay_{bid}"),
    )
    return str(cur.fetchone()[0])


def _past_dispatch(
    cur, bid: str, *, deadline: str | None = None, deadline_minutes_ago: int = 1
) -> None:
    if deadline is not None:
        cur.execute(
            """
            INSERT INTO booking_dispatch_state (
                booking_id, dispatch_starts_at, dispatch_deadline
            ) VALUES (%s, now() - interval '2 hours', %s::timestamptz)
            """,
            (bid, deadline),
        )
        return
    cur.execute(
        """
        INSERT INTO booking_dispatch_state (
            booking_id, dispatch_starts_at, dispatch_deadline
        ) VALUES (
            %s, now() - interval '2 hours',
            now() - make_interval(mins => %s)
        )
        """,
        (bid, deadline_minutes_ago),
    )


def _unique_slot_time(uniq) -> str:
    h = (int(uniq.id().replace("-", "")[:4], 16) % 12) + 8
    m = int(uniq.id().replace("-", "")[4:8], 16) % 60
    s = int(uniq.id().replace("-", "")[8:12], 16) % 60
    return f"{h:02d}:{m:02d}:{s:02d}"


def test_exhaust_after_admin_full_refund_succeeded_no_second_refund(uniq):
    """(a) Admin ₹61 succeeded, deadline passes: failed_no_pujari, no new refund."""
    conn = get_connection()
    bid = uniq.id()
    slot = _unique_slot_time(uniq)
    try:
        with conn.cursor() as cur:
            if not _migration_025(cur):
                pytest.skip("migration_025 not applied")
            _insert_requested_fee_booking(cur, bid, uniq.date, slot_time=slot)
            pay_id = _insert_payment(cur, bid)
            cur.execute(
                """
                INSERT INTO refunds (
                    id, payment_id, booking_id, amount, reason, status,
                    attempt_count, next_attempt_at, created_at
                ) VALUES (
                    gen_random_uuid(), %s, %s, 61, 'admin_override', 'succeeded',
                    0, now(), now()
                )
                """,
                (pay_id, bid),
            )
            _past_dispatch(cur, bid)
        conn.commit()

        with conn.cursor() as cur:
            result = exhaust_booking_no_pujari(cur, conn, bid)
        assert result.get("status") == "failed_no_pujari"

        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT st.code FROM bookings b
                JOIN status_types st ON st.id = b.status_id
                WHERE b.id = %s
                """,
                (bid,),
            )
            assert cur.fetchone()[0] == "failed_no_pujari"
            cur.execute(
                "SELECT COUNT(*), COALESCE(SUM(amount), 0) FROM refunds WHERE booking_id = %s",
                (bid,),
            )
            count, total = cur.fetchone()
        assert count == 1
        assert Decimal(str(total)) == FEE
    finally:
        conn.close()


def test_exhaust_partial_refund_then_no_pujari_remaining(uniq):
    """(b) Partial ₹30 succeeded → no_pujari refund of ₹31."""
    conn = get_connection()
    bid = uniq.id()
    slot = _unique_slot_time(uniq)
    try:
        with conn.cursor() as cur:
            if not _migration_025(cur):
                pytest.skip("migration_025 not applied")
            _insert_requested_fee_booking(cur, bid, uniq.date, slot_time=slot)
            pay_id = _insert_payment(cur, bid)
            cur.execute(
                """
                INSERT INTO refunds (
                    id, payment_id, booking_id, amount, reason, status,
                    attempt_count, next_attempt_at, created_at
                ) VALUES (
                    gen_random_uuid(), %s, %s, 30, 'admin_override', 'succeeded',
                    0, now(), now()
                )
                """,
                (pay_id, bid),
            )
            _past_dispatch(cur, bid)
        conn.commit()

        with conn.cursor() as cur:
            result = exhaust_booking_no_pujari(cur, conn, bid)
        assert result.get("status") == "failed_no_pujari"

        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT amount, reason, status FROM refunds
                WHERE booking_id = %s ORDER BY created_at
                """,
                (bid,),
            )
            rows = cur.fetchall()
        assert len(rows) == 2
        assert Decimal(str(rows[0][0])) == Decimal("30")
        assert Decimal(str(rows[1][0])) == Decimal("31")
        assert rows[1][1] == "no_pujari"
        assert rows[1][2] == "pending"
    finally:
        conn.close()


def test_exhaust_skips_refund_when_pending_admin_refund_exists(uniq):
    """(c) Pending admin refund — no second refund on exhaust."""
    conn = get_connection()
    bid = uniq.id()
    slot = _unique_slot_time(uniq)
    try:
        with conn.cursor() as cur:
            if not _migration_025(cur):
                pytest.skip("migration_025 not applied")
            _insert_requested_fee_booking(cur, bid, uniq.date, slot_time=slot)
            pay_id = _insert_payment(cur, bid)
            cur.execute(
                """
                INSERT INTO refunds (
                    id, payment_id, booking_id, amount, reason, status,
                    attempt_count, next_attempt_at, created_at
                ) VALUES (
                    gen_random_uuid(), %s, %s, 61, 'admin_override', 'pending',
                    0, now(), now()
                )
                """,
                (pay_id, bid),
            )
            _past_dispatch(cur, bid)
        conn.commit()

        with conn.cursor() as cur:
            result = exhaust_booking_no_pujari(cur, conn, bid)
        assert result.get("status") == "failed_no_pujari"

        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM refunds WHERE booking_id = %s", (bid,))
            assert cur.fetchone()[0] == 1
    finally:
        conn.close()


def test_exhaust_batch_second_booking_succeeds_when_first_raises(uniq):
    """(d) Two past-deadline bookings: first raises, second still exhausts same sweep."""
    conn = get_connection()
    bid_fail = uniq.id()
    bid_ok = str(uuid.uuid4())
    try:
        with conn.cursor() as cur:
            if not _migration_025(cur):
                pytest.skip("migration_025 not applied")
            _insert_requested_fee_booking(cur, bid_fail, uniq.date, slot_time="10:00:00")
            _insert_payment(cur, bid_fail)
            _past_dispatch(cur, bid_fail, deadline="1970-01-01T00:00:00+00:00")
            _insert_requested_fee_booking(cur, bid_ok, uniq.date, slot_time="11:00:00")
            _insert_payment(cur, bid_ok)
            _past_dispatch(cur, bid_ok, deadline="1970-01-02T00:00:00+00:00")
        conn.commit()

        real_exhaust = exhaust_booking_no_pujari

        def _side_effect(cur, inner_conn, booking_id: str):
            if booking_id == bid_fail:
                raise RuntimeError("simulated exhaust failure")
            return real_exhaust(cur, inner_conn, booking_id)

        with patch(
            "app.workers.dispatch.exhaust_booking_no_pujari", side_effect=_side_effect
        ):
            exhausted = exhaust_past_dispatch_deadline(conn)

        assert bid_ok in exhausted
        assert bid_fail not in exhausted

        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT st.code FROM bookings b
                JOIN status_types st ON st.id = b.status_id
                WHERE b.id = %s
                """,
                (bid_ok,),
            )
            assert cur.fetchone()[0] == "failed_no_pujari"
    finally:
        conn.close()


def test_safe_step_failure_does_not_block_later_sweep_steps_or_heartbeat(uniq):
    """(e) A failing _safe_step step: later steps and heartbeat still run."""
    conn = get_connection()
    try:
        with patch(
            "app.workers.sweep.release_expired_slot_holds",
            side_effect=RuntimeError("boom"),
        ):
            summary = run_sweep(conn, redis_client=None)

        assert summary["holds_released"] == 0
        assert "needs_initial_broadcast" in summary
        assert "dispatch_deadline_exhausted" in summary

        record_worker_heartbeat(conn, SWEEP_WORKER_NAME, {"test": uniq.id()})
    finally:
        conn.close()


@pytest.mark.asyncio
async def test_admin_full_refund_on_requested_booking_returns_409(session, seed, uniq):
    """(f) Full admin refund on requested booking → 409 Cancel the booking first."""
    bid = uniq.id()
    slot_time = _unique_slot_time(uniq)
    async with session.begin():
        row = await session.execute(
            text(
                """
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'bookings'
                  AND column_name = 'booking_fee'
                """
            )
        )
        if row.scalar() is None:
            pytest.skip("migration_025 not applied")
        await session.execute(
            text(
                """
                INSERT INTO bookings (
                    id, user_id, puja_id, address_id, status_id, cancellation_policy_id,
                    scheduled_date, scheduled_time, duration_minutes, total_amount,
                    amount_due_online, amount_due_offline, booking_fee, payment_mode, paid_at,
                    dispatch_mode, booking_class, created_at, updated_at
                ) VALUES (
                    :bid, :uid, :puja, :addr,
                    (SELECT id FROM status_types WHERE domain='booking' AND code='requested'),
                    (SELECT id FROM cancellation_policies WHERE name='standard'),
                    CURRENT_DATE + 1, CAST(:st AS time), 90, 2100, 0, 2100, 61,
                    'booking_fee', now(), 'broadcast', 'advance', now(), now()
                )
                """
            ),
            {
                "bid": bid,
                "uid": CUSTOMER,
                "puja": PUJA,
                "addr": ADDRESS,
                "st": slot_time,
            },
        )
        await session.execute(
            text(
                """
                INSERT INTO payments (
                    id, booking_id, amount, idempotency_key, gateway_txn_id, status, created_at
                ) VALUES (
                    gen_random_uuid(), :bid, 61, :ik, :gw, 'success', now()
                )
                """
            ),
            {"bid": bid, "ik": f"idem_{bid}", "gw": f"pay_{bid}"},
        )

    actor = Principal(
        user_id=uuid.UUID(CUSTOMER),
        app_context="admin",
        roles=("admin",),
    )
    with pytest.raises(HTTPException) as exc:
        await create_refund_override(
            session,
            actor=actor,
            amount=FEE,
            booking_id=uuid.UUID(bid),
        )
    assert exc.value.status_code == 409
    assert "Cancel the booking first" in str(exc.value.detail)