"""min_booking_lead_hours gate — SLOT_TOO_SOON (§21.6.A launch)."""
from __future__ import annotations

import datetime as dt
import json
import uuid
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
async def test_slot_hold_advance_night_returns_201_with_warning(session, seed, monkeypatch):
    """Night rules are warnings on slot-holds; checkout still blocked at POST /bookings."""
    from app.api.v1.endpoints import bookings as bookings_ep
    from app.core.dependencies import Principal
    from app.schemas.booking import SlotHoldRequest

    user_id = uuid.UUID("aaaaaaaa-0000-0000-0000-000000000001")
    now = dt.datetime(2036, 6, 10, 10, 0, tzinfo=dt.timezone.utc)
    slot_date = dt.date(2036, 6, 20)
    slot_time = dt.time(3, 0)

    class _FixedDatetime(dt.datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001
            return now if tz is None else now.astimezone(tz)

    monkeypatch.setattr(bookings_ep.dt, "datetime", _FixedDatetime)

    resp = await bookings_ep.create_slot_hold(
        SlotHoldRequest(date=slot_date, time=slot_time, pujari_id=None),
        Principal(user_id=user_id, app_context="customer", roles=()),
        session,
    )
    assert resp.advisory_booking_class == "advance"
    assert len(resp.gate_warnings) == 1
    assert resp.gate_warnings[0].code == "NIGHT_BOOKINGS_DISABLED"


@pytest.mark.asyncio
async def test_slot_too_soon_message_includes_default_rm_phone(session, seed):
    from app.services.booking_gate import assert_slot_hold_gate, resolve_booking_gate_settings

    rm_phone = "+919999988877"
    rm_id = uuid.uuid4()
    await session.execute(
        text(
            """
            INSERT INTO relationship_managers (id, name, phone, is_active)
            VALUES (:id, 'Gate RM', :ph, true)
            """
        ),
        {"id": str(rm_id), "ph": rm_phone},
    )
    await session.execute(
        text(
            """
            INSERT INTO platform_settings (key, value_json)
            VALUES (
                'default_relationship_manager_id',
                CAST(:val AS jsonb)
            )
            ON CONFLICT (key) DO UPDATE SET value_json = CAST(:val AS jsonb)
            """
        ),
        {"val": json.dumps({"relationship_manager_id": str(rm_id)})},
    )
    await session.execute(
        text("DELETE FROM platform_settings WHERE key = 'support_phone'")
    )
    await session.commit()

    settings = await resolve_booking_gate_settings(session)
    now = dt.datetime(2026, 7, 20, 9, 0, tzinfo=_TZ)
    slot_date = dt.date(2026, 7, 20)
    slot_time = dt.time(20, 30)
    with pytest.raises(HTTPException) as exc:
        assert_slot_hold_gate(slot_date, slot_time, settings, now=now)
    assert exc.value.detail["code"] == "SLOT_TOO_SOON"
    assert rm_phone in exc.value.detail["message"]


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