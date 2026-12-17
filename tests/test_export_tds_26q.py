"""26Q export — ledger net TDS and taxable-base net for a period.

Each test provisions a brand-new pujari and asserts only that pujari's row, so the
suite is rerunnable against a persistent dev DB without teardown (the ledger has no
cascade that clears these rows, and the export groups by pujari across the period).
"""
from __future__ import annotations

import datetime as dt
import os
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from scripts.export_tds_26q import fetch_export_rows

pytestmark = pytest.mark.booking_fee_launch

_MAR_2026 = dt.datetime(2099, 1, 15, 12, 0, 0, tzinfo=dt.UTC)
_MAR_START = dt.datetime(2099, 1, 1, tzinfo=dt.UTC)
_MAR_END = dt.datetime(2099, 1, 31, 23, 59, 59, 999999, tzinfo=dt.UTC)
_APR_2026 = dt.datetime(2099, 2, 10, 12, 0, 0, tzinfo=dt.UTC)
_APR_START = dt.datetime(2099, 2, 1, tzinfo=dt.UTC)
_APR_END = dt.datetime(2099, 2, 28, 23, 59, 59, 999999, tzinfo=dt.UTC)


def _sync_url() -> str:
    url = os.environ.get("DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:5433/Mana_Guruji")
    return url.replace("postgresql+psycopg://", "postgresql://").replace(
        "postgresql+asyncpg://", "postgresql://"
    )


async def _fresh_pujari(session) -> uuid.UUID:
    """A unique, verified pujari per run — keeps the export assertions rerunnable."""
    uid = uuid.uuid4()
    pid = uuid.uuid4()
    phone = "+91" + str(uid.int).zfill(10)[:10]
    await session.execute(
        text("INSERT INTO users (id, full_name, phone) VALUES (:uid, '26Q Export Test', :ph)"),
        {"uid": str(uid), "ph": phone},
    )
    await session.execute(
        text(
            "INSERT INTO pujaris (id, user_id, verification_status) "
            "VALUES (:pid, :uid, 'verified')"
        ),
        {"pid": str(pid), "uid": str(uid)},
    )
    return pid


async def _insert_ledger_row(
    session,
    *,
    pujari_id: uuid.UUID,
    entry_type: str,
    gross: Decimal,
    tds: Decimal,
    created_at: dt.datetime,
) -> None:
    # booking_id NULL: the export groups by pujari, and the per-booking accrual unique
    # index excludes NULLs, so a run needs no bookings and cannot collide with another.
    await session.execute(
        text(
            """
            INSERT INTO pujari_tds_facilitation_ledger (
                id, pujari_id, booking_id, entry_type, gross_amount, tds_amount, fy_start, created_at
            ) VALUES (
                gen_random_uuid(), :pid, NULL, :et, :gross, :tds, '2025-04-01', :created_at
            )
            """
        ),
        {
            "pid": str(pujari_id),
            "et": entry_type,
            "gross": str(gross),
            "tds": str(tds),
            "created_at": created_at,
        },
    )


def _row_for(rows: list[dict[str, str]], pujari_id: uuid.UUID) -> dict[str, str] | None:
    return next((r for r in rows if r["pujari_id"] == str(pujari_id)), None)


@pytest.mark.asyncio
async def test_export_ledger_net_two_accruals_one_reversal(engine, seed):
    import psycopg

    maker = __import__(
        "sqlalchemy.ext.asyncio", fromlist=["async_sessionmaker"]
    ).async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        async with session.begin():
            pid = await _fresh_pujari(session)
            await _insert_ledger_row(
                session,
                pujari_id=pid,
                entry_type="accrual",
                gross=Decimal("1000"),
                tds=Decimal("10.00"),
                created_at=_MAR_2026,
            )
            await _insert_ledger_row(
                session,
                pujari_id=pid,
                entry_type="accrual",
                gross=Decimal("500"),
                tds=Decimal("5.00"),
                created_at=_MAR_2026 + dt.timedelta(days=1),
            )
            await _insert_ledger_row(
                session,
                pujari_id=pid,
                entry_type="reversal",
                gross=Decimal("200"),
                tds=Decimal("3.00"),
                created_at=_MAR_2026 + dt.timedelta(days=2),
            )

    with psycopg.connect(_sync_url()) as conn:
        rows = fetch_export_rows(conn, period_start=_MAR_START, period_end=_MAR_END)

    row = _row_for(rows, pid)
    assert row is not None, "the fresh pujari must appear in the period export"
    assert row["pujari_id"] == str(pid)
    assert Decimal(row["amount_on_which_tds_deducted"]) == Decimal("1300.00")
    assert Decimal(row["tds_deducted"]) == Decimal("12.00")
    assert row["first_txn_date"] == "2099-01-15"
    assert row["last_txn_date"] == "2099-01-17"
    assert row["PAN"] == ""
    assert row["section"] == "194-O"


@pytest.mark.asyncio
async def test_export_excludes_fully_reversed_pujari(engine, seed):
    import psycopg

    maker = __import__(
        "sqlalchemy.ext.asyncio", fromlist=["async_sessionmaker"]
    ).async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        async with session.begin():
            pid = await _fresh_pujari(session)
            await _insert_ledger_row(
                session,
                pujari_id=pid,
                entry_type="accrual",
                gross=Decimal("100"),
                tds=Decimal("10.00"),
                created_at=_APR_2026,
            )
            await _insert_ledger_row(
                session,
                pujari_id=pid,
                entry_type="reversal",
                gross=Decimal("100"),
                tds=Decimal("10.00"),
                created_at=_APR_2026 + dt.timedelta(hours=1),
            )

    with psycopg.connect(_sync_url()) as conn:
        rows = fetch_export_rows(conn, period_start=_APR_START, period_end=_APR_END)

    # Net TDS is zero, so HAVING tds > 0 must drop this pujari from the worksheet.
    assert _row_for(rows, pid) is None


def test_deposit_round_footer_math():
    from app.services.pricing_tds_v3 import deposit_round_inr

    assert deposit_round_inr(Decimal("12.00")) == Decimal("10")
    assert deposit_round_inr(Decimal("15.00")) == Decimal("20")
