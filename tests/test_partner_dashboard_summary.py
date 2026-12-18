"""GET /v1/me/dashboard-summary — partner header aggregates."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.core.dependencies import Principal, require_context
from app.services.partner_dashboard_summary import (
    partner_dashboard_aggregate_sql,
    partner_dashboard_summary,
)

MIGRATION_042 = Path(__file__).resolve().parents[1] / "spec/db/migration_042.sql"

PUJARI_USER_1 = uuid.UUID("bbbbbbbb-0000-0000-0000-000000000001")
PUJARI_USER_2 = uuid.UUID("bbbbbbbb-0000-0000-0000-000000000002")
PUJARI_ID_1 = uuid.UUID("cccccccc-0000-0000-0000-000000000001")
PUJARI_ID_2 = uuid.UUID("cccccccc-0000-0000-0000-000000000002")
CUSTOMER = uuid.UUID("aaaaaaaa-0000-0000-0000-000000000001")
PUJA = "11111111-1111-1111-1111-111111111111"
ADDRESS = "dddddddd-0000-0000-0000-000000000001"


def _pujari(user_id: uuid.UUID = PUJARI_USER_1) -> Principal:
    return Principal(user_id=user_id, app_context="pujari", roles=())


def _customer() -> Principal:
    return Principal(user_id=CUSTOMER, app_context="customer", roles=())


@pytest.fixture(scope="module", autouse=True)
def _ensure_migration_042(engine):
    import asyncio

    from sqlalchemy.ext.asyncio import async_sessionmaker

    async def _apply() -> None:
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            col = (
                await session.execute(
                    text(
                        """
                        SELECT 1 FROM information_schema.columns
                        WHERE table_schema = 'public'
                          AND table_name = 'bookings'
                          AND column_name = 'completed_at'
                        """
                    )
                )
            ).scalar_one_or_none()
            if col is not None:
                return
            await session.execute(text(MIGRATION_042.read_text(encoding="utf-8")))
            await session.commit()

    import asyncio

    asyncio.run(_apply())


async def _completed_status_id(session) -> int:
    return (
        await session.execute(
            text(
                "SELECT id FROM status_types WHERE domain='booking' AND code='completed'"
            )
        )
    ).scalar_one()


async def _insert_completed_booking(
    session,
    uniq,
    pujari_id: uuid.UUID,
    *,
    completed_at_sql: str = "now()",
    payment_mode: str = "booking_fee",
    amount_due_online: str = "0",
    amount_due_offline: str = "2100.00",
    booking_fee: str = "61",
    balance_collected: str = "2100.00",
    total_amount: str = "2100.00",
    slot_date: str | None = None,
) -> str:
    bid = uniq.id()
    h = (int(uniq.id().replace("-", "")[:4], 16) % 12) + 8
    m = int(uniq.id().replace("-", "")[4:8], 16) % 60
    slot_time = f"{h:02d}:{m:02d}:00"
    completed_id = await _completed_status_id(session)
    await session.execute(
        text(
            f"""
            INSERT INTO bookings (
                id, user_id, pujari_id, puja_id, address_id, status_id,
                cancellation_policy_id, scheduled_date, scheduled_time,
                duration_minutes, total_amount, amount_due_online,
                amount_due_offline, booking_fee, payment_mode,
                balance_collected_at, balance_collected_amount,
                balance_collected_by, balance_collection_method,
                paid_at, dispatch_mode, booking_class, completed_at,
                created_at, updated_at
            ) VALUES (
                :bid, :uid, :pid, :puja, :addr, :st,
                (SELECT id FROM cancellation_policies WHERE name='standard'),
                :d, CAST(:t AS time), 90, :total, :online, :offline, :fee,
                :pmode, now(), :bal, :uid, 'cash', now(), 'broadcast', 'advance',
                {completed_at_sql}, now(), now()
            )
            """
        ),
        {
            "bid": bid,
            "uid": str(CUSTOMER),
            "pid": str(pujari_id),
            "puja": PUJA,
            "addr": ADDRESS,
            "st": completed_id,
            "d": slot_date or uniq.date,
            "t": slot_time,
            "total": total_amount,
            "online": amount_due_online,
            "offline": amount_due_offline,
            "fee": booking_fee,
            "pmode": payment_mode,
            "bal": balance_collected,
        },
    )
    return bid


@pytest.mark.asyncio
async def test_booking_fee_earned_cash_only(session, seed, uniq):
    before = await partner_dashboard_summary(session, pujari_id=PUJARI_ID_2)
    await _insert_completed_booking(session, uniq, PUJARI_ID_2)
    await session.commit()

    data = await partner_dashboard_summary(session, pujari_id=PUJARI_ID_2)
    assert (
        Decimal(data["today_inr"]) - Decimal(before["today_inr"])
    ) == Decimal("2100.00")
    assert data["today_jobs"] == before["today_jobs"] + 1


@pytest.mark.asyncio
async def test_advance_balance_online_plus_cash(session, seed, uniq):
    before = await partner_dashboard_summary(session, pujari_id=PUJARI_ID_2)
    await _insert_completed_booking(
        session,
        uniq,
        PUJARI_ID_2,
        payment_mode="advance_balance",
        amount_due_online="250",
        amount_due_offline="1850",
        booking_fee="0",
        balance_collected="1850",
    )
    await session.commit()

    data = await partner_dashboard_summary(session, pujari_id=PUJARI_ID_2)
    assert (
        Decimal(data["today_inr"]) - Decimal(before["today_inr"])
    ) == Decimal("2100.00")
    assert data["settlement_note"] is not None


@pytest.mark.asyncio
async def test_two_pujaris_isolated_totals(session, seed, uniq):
    b1 = await partner_dashboard_summary(session, pujari_id=PUJARI_ID_1)
    b2 = await partner_dashboard_summary(session, pujari_id=PUJARI_ID_2)
    await _insert_completed_booking(
        session,
        uniq,
        PUJARI_ID_1,
        balance_collected="1000.00",
        amount_due_offline="1000.00",
        total_amount="1000.00",
        slot_date=uniq.date,
    )
    await _insert_completed_booking(
        session,
        uniq,
        PUJARI_ID_2,
        balance_collected="500.00",
        amount_due_offline="500.00",
        total_amount="500.00",
        slot_date=uniq.date2,
    )
    await session.commit()

    d1 = await partner_dashboard_summary(session, pujari_id=PUJARI_ID_1)
    d2 = await partner_dashboard_summary(session, pujari_id=PUJARI_ID_2)
    assert Decimal(d1["today_inr"]) - Decimal(b1["today_inr"]) == Decimal("1000.00")
    assert Decimal(d2["today_inr"]) - Decimal(b2["today_inr"]) == Decimal("500.00")


@pytest.mark.asyncio
async def test_today_boundary_ist(session, seed, uniq):
    pid = await _ephemeral_pujari(session, uniq)
    before = await partner_dashboard_summary(session, pujari_id=pid)
    await _insert_completed_booking(
        session,
        uniq,
        pid,
        completed_at_sql="(date_trunc('day', now() AT TIME ZONE 'Asia/Kolkata') "
        "AT TIME ZONE 'Asia/Kolkata') - interval '1 minute'",
    )
    await session.commit()
    data = await partner_dashboard_summary(session, pujari_id=pid)
    assert data["today_jobs"] == before["today_jobs"]
    assert Decimal(data["today_inr"]) == Decimal(before["today_inr"])

    u_after = uniq
    await _insert_completed_booking(
        session,
        u_after,
        pid,
        balance_collected="100.00",
        amount_due_offline="100.00",
        total_amount="100.00",
        completed_at_sql="(date_trunc('day', now() AT TIME ZONE 'Asia/Kolkata') "
        "AT TIME ZONE 'Asia/Kolkata') + interval '1 second'",
        slot_date=u_after.date2,
    )
    await session.commit()
    after = await partner_dashboard_summary(session, pujari_id=pid)
    assert after["today_jobs"] == before["today_jobs"] + 1
    assert Decimal(after["today_inr"]) - Decimal(before["today_inr"]) == Decimal(
        "100.00"
    )


@pytest.mark.asyncio
async def test_week_boundary_monday(session, seed, uniq):
    pid = await _ephemeral_pujari(session, uniq)
    before = await partner_dashboard_summary(session, pujari_id=pid)
    await _insert_completed_booking(
        session,
        uniq,
        pid,
        completed_at_sql="(date_trunc('week', now() AT TIME ZONE 'Asia/Kolkata') "
        "AT TIME ZONE 'Asia/Kolkata') - interval '1 minute'",
    )
    await session.commit()
    data = await partner_dashboard_summary(session, pujari_id=pid)
    assert data["week_jobs"] == before["week_jobs"]
    assert Decimal(data["week_inr"]) == Decimal(before["week_inr"])

    u_after = uniq
    await _insert_completed_booking(
        session,
        u_after,
        pid,
        balance_collected="50.00",
        amount_due_offline="50.00",
        total_amount="50.00",
        completed_at_sql="(date_trunc('week', now() AT TIME ZONE 'Asia/Kolkata') "
        "AT TIME ZONE 'Asia/Kolkata') + interval '1 second'",
        slot_date=u_after.date2,
    )
    await session.commit()
    after = await partner_dashboard_summary(session, pujari_id=pid)
    assert after["week_jobs"] == before["week_jobs"] + 1
    assert Decimal(after["week_inr"]) - Decimal(before["week_inr"]) == Decimal("50.00")


@pytest.mark.asyncio
async def test_excludes_in_progress(session, seed, uniq):
    bid = uniq.id()
    in_progress = (
        await session.execute(
            text(
                "SELECT id FROM status_types WHERE domain='booking' AND code='in_progress'"
            )
        )
    ).scalar_one()
    await session.execute(
        text(
            """
            INSERT INTO bookings (
                id, user_id, pujari_id, puja_id, address_id, status_id,
                cancellation_policy_id, scheduled_date, scheduled_time,
                duration_minutes, total_amount, amount_due_online,
                amount_due_offline, booking_fee, payment_mode,
                paid_at, dispatch_mode, booking_class, created_at, updated_at
            ) VALUES (
                :bid, :uid, :pid, :puja, :addr, :st,
                (SELECT id FROM cancellation_policies WHERE name='standard'),
                :d, CAST(:t AS time), 90, 2100, 0, 2100, 61, 'booking_fee',
                now(), 'broadcast', 'advance', now(), now()
            )
            """
        ),
        {
            "bid": bid,
            "uid": str(CUSTOMER),
            "pid": str(PUJARI_ID_1),
            "puja": PUJA,
            "addr": ADDRESS,
            "st": in_progress,
            "d": uniq.date,
            "t": "11:00:00",
        },
    )
    await session.commit()
    data = await partner_dashboard_summary(session, pujari_id=PUJARI_ID_1)
    assert all(bid not in str(v) for v in data.values())
    row = (
        await session.execute(
            text("SELECT completed_at FROM bookings WHERE id = :bid"), {"bid": bid}
        )
    ).scalar_one()
    assert row is None


async def _ephemeral_pujari(session, uniq) -> uuid.UUID:
    uid = uuid.uuid4()
    pid = uuid.uuid4()
    phone = f"+9199{uniq.id().replace('-', '')[:8]}"
    await session.execute(
        text(
            "INSERT INTO users (id, full_name, phone) VALUES (:id, 'R', :ph) "
            "ON CONFLICT (id) DO NOTHING"
        ),
        {"id": str(uid), "ph": phone},
    )
    await session.execute(
        text(
            "INSERT INTO pujaris (id, user_id, verification_status) "
            "VALUES (:pid, :uid, 'verified') ON CONFLICT (user_id) DO NOTHING"
        ),
        {"pid": str(pid), "uid": str(uid)},
    )
    return pid


@pytest.mark.asyncio
async def test_rating_avg_and_five_point_zero(session, seed, uniq):
    pid = await _ephemeral_pujari(session, uniq)
    ratings = [5, 5, 5, 5, 4, 4, 5, 5, 5, 5]
    base_day = dt.date.fromisoformat(uniq.date)
    for i, r in enumerate(ratings):
        day = (base_day + dt.timedelta(days=i)).isoformat()
        bid = await _insert_completed_booking(session, uniq, pid, slot_date=day)
        await session.execute(
            text(
                """
                INSERT INTO reviews (id, booking_id, user_id, pujari_id, rating)
                VALUES (gen_random_uuid(), :bid, :uid, :pj, :rating)
                """
            ),
            {
                "bid": bid,
                "uid": str(CUSTOMER),
                "pj": str(pid),
                "rating": r,
            },
        )
    await session.commit()
    data = await partner_dashboard_summary(session, pujari_id=pid)
    assert data["rating_count"] == 10
    assert data["rating"] == "4.8"

    pid5 = await _ephemeral_pujari(session, uniq)
    base5 = dt.date.fromisoformat(uniq.date2)
    for i in range(5):
        day = (base5 + dt.timedelta(days=i)).isoformat()
        bid = await _insert_completed_booking(session, uniq, pid5, slot_date=day)
        await session.execute(
            text(
                """
                INSERT INTO reviews (id, booking_id, user_id, pujari_id, rating)
                VALUES (gen_random_uuid(), :bid, :uid, :pj, 5)
                """
            ),
            {"bid": bid, "uid": str(CUSTOMER), "pj": str(pid5)},
        )
    await session.commit()
    data5 = await partner_dashboard_summary(session, pujari_id=pid5)
    assert data5["rating"] == "5.0"


@pytest.mark.asyncio
async def test_customer_forbidden():
    pujari_only = require_context("pujari")
    with pytest.raises(HTTPException) as exc:
        await pujari_only(principal=_customer())
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_trigger_sets_completed_at_on_status_update(session, seed, uniq):
    bid = uniq.id()
    in_progress = (
        await session.execute(
            text(
                "SELECT id FROM status_types WHERE domain='booking' AND code='in_progress'"
            )
        )
    ).scalar_one()
    confirmed = (
        await session.execute(
            text(
                "SELECT id FROM status_types WHERE domain='booking' AND code='confirmed'"
            )
        )
    ).scalar_one()
    completed = await _completed_status_id(session)
    await session.execute(
        text(
            """
            INSERT INTO bookings (
                id, user_id, pujari_id, puja_id, address_id, status_id,
                cancellation_policy_id, scheduled_date, scheduled_time,
                duration_minutes, total_amount, amount_due_online,
                amount_due_offline, booking_fee, payment_mode,
                paid_at, dispatch_mode, booking_class, created_at, updated_at
            ) VALUES (
                :bid, :uid, :pid, :puja, :addr, :st,
                (SELECT id FROM cancellation_policies WHERE name='standard'),
                :d, CAST('12:00:00' AS time), 90, 2100, 0, 2100, 61, 'booking_fee',
                now(), 'broadcast', 'advance', now(), now()
            )
            """
        ),
        {
            "bid": bid,
            "uid": str(CUSTOMER),
            "pid": str(PUJARI_ID_1),
            "puja": PUJA,
            "addr": ADDRESS,
            "st": confirmed,
            "d": uniq.date,
        },
    )
    await session.execute(
        text("UPDATE bookings SET status_id = :st WHERE id = :bid"),
        {"st": in_progress, "bid": bid},
    )
    await session.execute(
        text("UPDATE bookings SET status_id = :st WHERE id = :bid"),
        {"st": completed, "bid": bid},
    )
    await session.commit()
    ts = (
        await session.execute(
            text("SELECT completed_at FROM bookings WHERE id = :bid"), {"bid": bid}
        )
    ).scalar_one()
    assert ts is not None


@pytest.mark.asyncio
async def test_explain_uses_pujari_completed_index(session, seed, uniq):
    col = (
        await session.execute(
            text(
                """
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'bookings' AND column_name = 'completed_at'
                """
            )
        )
    ).scalar_one_or_none()
    if col is None:
        pytest.skip("migration_042 not applied")

    await _insert_completed_booking(session, uniq, PUJARI_ID_1)
    await session.commit()

    await session.execute(text("ANALYZE bookings"))
    await session.commit()
    await session.execute(text("SET LOCAL enable_seqscan = off"))
    plan = (
        await session.execute(
            text("EXPLAIN " + partner_dashboard_aggregate_sql()),
            {"pid": str(PUJARI_ID_1), "tz": "Asia/Kolkata"},
        )
    ).all()
    plan_text = "\n".join(row[0] for row in plan)
    assert "ix_bookings_pujari_completed_at" in plan_text