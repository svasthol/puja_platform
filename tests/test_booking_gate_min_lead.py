"""min_booking_lead_hours gate — SLOT_TOO_SOON (§21.6.A launch)."""
from __future__ import annotations

import datetime as dt
import zoneinfo

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.services.booking_gate import (
    assert_booking_gate,
    too_soon_error_code,
    BookingGateSettings,
    compute_lead_hours,
    slot_datetime,
)

_TZ = zoneinfo.ZoneInfo("Asia/Kolkata")


def test_too_soon_error_between_zero_and_min():
    assert too_soon_error_code(11.9, 12) == "SLOT_TOO_SOON"
    assert too_soon_error_code(12.0, 12) is None
    assert too_soon_error_code(12.1, 12) is None


def test_assert_booking_gate_rejects_inside_min_lead():
    settings = BookingGateSettings(min_booking_lead_hours=12)
    now = dt.datetime(2026, 7, 20, 9, 0, tzinfo=_TZ)
    slot_date = dt.date(2026, 7, 20)
    slot_time = dt.time(20, 30)
    with pytest.raises(HTTPException) as exc:
        assert_booking_gate(slot_date, slot_time, settings, now=now)
    assert exc.value.detail["code"] == "SLOT_TOO_SOON"


def test_assert_booking_gate_accepts_at_twelve_hours_one_minute():
    settings = BookingGateSettings(min_booking_lead_hours=12)
    now = dt.datetime(2026, 7, 20, 8, 0, tzinfo=_TZ)
    slot_date = dt.date(2026, 7, 20)
    slot_time = dt.time(20, 1)
    lead = compute_lead_hours(slot_date, slot_time, now=now)
    assert lead > 12
    assert_booking_gate(slot_date, slot_time, settings, now=now)


@pytest.mark.asyncio
async def test_app_config_exposes_min_booking_lead_hours(session, seed):
    from app.services.app_config import load_app_config

    await session.execute(
        text(
            """
            INSERT INTO platform_settings (key, value_json)
            VALUES ('min_booking_lead_hours', '12'::jsonb)
            ON CONFLICT (key) DO UPDATE SET value_json = '12'::jsonb
            """
        )
    )
    await session.commit()
    cfg = await load_app_config(session)
    assert cfg.min_booking_lead_hours == 12