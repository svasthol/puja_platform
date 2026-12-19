"""Advance dispatch timeline — urgency flip + fail deadline (launch values)."""
from __future__ import annotations

import datetime as dt
import zoneinfo

from app.services.dispatch_launch import LaunchDispatchSettings, compute_dispatch_windows, slot_datetime
from app.services.escalated_delivery import effective_flip_at

_TZ = zoneinfo.ZoneInfo("Asia/Kolkata")


def test_nine_am_slot_deadline_and_quiet_flip():
    settings = LaunchDispatchSettings(
        urgency_escalation_lead_hours=6,
        advance_dispatch_fail_hours=3,
    )
    slot_d, slot_t = dt.date(2026, 7, 16), dt.time(9, 0)
    pay = dt.datetime(2026, 7, 15, 9, 0, tzinfo=_TZ)
    _, deadline = compute_dispatch_windows(
        slot_d, slot_t, settings, booking_class="advance", now=pay
    )
    slot = slot_datetime(slot_d, slot_t)
    assert deadline == slot - dt.timedelta(hours=3)
    assert deadline == dt.datetime(2026, 7, 16, 6, 0, tzinfo=_TZ)

    flip = effective_flip_at(slot, 6, dt.time(22, 0), dt.time(8, 0))
    assert flip == dt.datetime(2026, 7, 15, 21, 30, tzinfo=_TZ)


def test_six_pm_slot_urgency_noon_deadline_three_pm():
    settings = LaunchDispatchSettings(
        urgency_escalation_lead_hours=6,
        advance_dispatch_fail_hours=3,
    )
    slot_d, slot_t = dt.date(2026, 7, 16), dt.time(18, 0)
    slot = slot_datetime(slot_d, slot_t)
    flip = effective_flip_at(slot, settings.urgency_escalation_lead_hours, dt.time(22, 0), dt.time(8, 0))
    assert flip == dt.datetime(2026, 7, 16, 12, 0, tzinfo=_TZ)
    _, deadline = compute_dispatch_windows(
        slot_d, slot_t, settings, booking_class="advance", now=dt.datetime(2026, 7, 15, 10, 0, tzinfo=_TZ)
    )
    assert deadline == dt.datetime(2026, 7, 16, 15, 0, tzinfo=_TZ)