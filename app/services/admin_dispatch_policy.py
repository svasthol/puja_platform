"""Admin read/write for launch dispatch platform_settings (DISPATCH_FLOW, migration 012/014)."""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.dispatch_launch import (
    DISPATCH_PLATFORM_SETTING_KEYS,
    LaunchDispatchSettings,
    _bool_setting,
    _int_setting,
    _settings_from_rows,
    slot_datetime,
)
from app.services.escalated_delivery import effective_flip_at
from app.services.reconfirmation import parse_hhmm

_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):[0-5]\d$")

_ADMIN_DISPATCH_EXTRA_KEYS = (
    "night_bookings_enabled",
    "reconfirm_lead_hours",
    "reconfirm_ping_hours_before_slot",
    "reconfirm_quiet_hours_start",
    "reconfirm_quiet_hours_end",
)

ADMIN_DISPATCH_POLICY_KEYS: tuple[str, ...] = (
    *DISPATCH_PLATFORM_SETTING_KEYS,
    *_ADMIN_DISPATCH_EXTRA_KEYS,
)

AUDIT_ENTITY_ID = "dispatch_policy"


@dataclass(frozen=True)
class DispatchPolicyView:
  """Flattened policy for admin GET/PUT — mirrors worker + booking-gate consumers."""

  min_booking_lead_hours: int
  instant_lead_hours: int
  instant_dispatch_minutes: int
  advance_dispatch_start_hours: int
  advance_dispatch_fail_hours: int
  reoffer_cooldown_minutes: int
  dispatch_buffer_minutes: int
  immediate_dispatch_on_payment: bool
  instant_offer_ttl_seconds: int
  advance_offer_ttl_hours: int
  max_live_advance_offers_per_pujari: int
  rm_escalation_hours_no_accept: int
  rm_escalation_t24_hours: int
  max_offer_rounds: int
  urgency_escalation_lead_hours: int
  escalated_offer_ttl_seconds: int
  rebroadcast_on_urgency_flip: bool
  advance_duty_stale_hours: int
  advance_duty_union_enabled: bool
  night_bookings_enabled: bool
  reconfirm_lead_hours: int
  reconfirm_ping_hours_before_slot: int
  reconfirm_quiet_hours_start: str
  reconfirm_quiet_hours_end: str
  updated_at: str | None = None


@dataclass(frozen=True)
class DispatchPolicyPreview:
    slot: str
    urgent_at: str
    stops_at: str


def compute_dispatch_policy_preview(view: DispatchPolicyView) -> DispatchPolicyPreview:
    """Example 09:00 IST slot — urgent flip (quiet clamp) and automated fail time."""
    example_date = dt.date(2026, 7, 15)
    example_time = dt.time(9, 0)
    slot_local = slot_datetime(example_date, example_time)
    quiet_start = parse_hhmm(view.reconfirm_quiet_hours_start, dt.time(22, 0))
    quiet_end = parse_hhmm(view.reconfirm_quiet_hours_end, dt.time(8, 0))
    urgent = effective_flip_at(
        slot_local, view.urgency_escalation_lead_hours, quiet_start, quiet_end
    )
    stops = slot_local - dt.timedelta(hours=view.advance_dispatch_fail_hours)

    def _fmt(ts: dt.datetime) -> str:
        return ts.astimezone(slot_local.tzinfo).strftime("%Y-%m-%d %H:%M %Z")

    return DispatchPolicyPreview(
        slot="09:00",
        urgent_at=_fmt(urgent),
        stops_at=_fmt(stops),
    )


def _hhmm_to_json(value: str) -> str:
    if not _TIME_RE.match(value.strip()):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Quiet hours must be HH:MM (24h), e.g. 22:00",
        )
    return json.dumps(value.strip())


def _hhmm_from_row(raw: Any, default: dt.time) -> str:
    t = parse_hhmm(raw, default)
    return t.strftime("%H:%M")


def _validate_policy(view: DispatchPolicyView) -> None:
    if view.advance_dispatch_fail_hours >= view.advance_dispatch_start_hours + view.instant_lead_hours:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "advance_dispatch_fail_hours is unusually large relative to start/lead; check slot fail window.",
        )
    if view.instant_offer_ttl_seconds >= view.instant_dispatch_minutes * 60:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "instant_offer_ttl_seconds should stay below instant_dispatch_minutes window.",
        )
    if view.urgency_escalation_lead_hours <= view.advance_dispatch_fail_hours:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "urgency_escalation_lead_hours must be greater than advance_dispatch_fail_hours.",
        )
    if view.urgency_escalation_lead_hours < view.instant_lead_hours:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "urgency_escalation_lead_hours: must be >= instant_lead_hours (modal threshold).",
        )
    if not 2 <= view.min_booking_lead_hours <= 72:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "min_booking_lead_hours: must be between 2 and 72.",
        )
    if view.min_booking_lead_hours <= view.urgency_escalation_lead_hours:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "min_booking_lead_hours: must be greater than urgency_escalation_lead_hours.",
        )
    if view.rm_escalation_t24_hours > view.min_booking_lead_hours:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "rm_escalation_t24_hours: must be less than or equal to min_booking_lead_hours.",
        )
    if view.rm_escalation_t24_hours <= view.advance_dispatch_fail_hours:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "rm_escalation_t24_hours: must be greater than advance_dispatch_fail_hours.",
        )
    min_minutes = view.min_booking_lead_hours * 60
    instant_window = view.dispatch_buffer_minutes + view.instant_dispatch_minutes
    if min_minutes < instant_window:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "min_booking_lead_hours: too small for dispatch_buffer_minutes + "
            "instant_dispatch_minutes — increase min_booking_lead_hours or reduce buffer/instant window.",
        )
    if not 1 <= view.reconfirm_lead_hours <= 48:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "reconfirm_lead_hours: must be between 1 and 48.",
        )
    if not 1 <= view.reconfirm_ping_hours_before_slot <= 48:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "reconfirm_ping_hours_before_slot: must be between 1 and 48.",
        )
    if view.reconfirm_ping_hours_before_slot > view.reconfirm_lead_hours:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "reconfirm_ping_hours_before_slot: must be less than or equal to reconfirm_lead_hours.",
        )
    if not 1 <= view.advance_duty_stale_hours <= 48:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "advance_duty_stale_hours: must be between 1 and 48.",
        )


def _dispatch_json_value(key: str, view: DispatchPolicyView) -> Any:
    if key in (
        "immediate_dispatch_on_payment",
        "night_bookings_enabled",
        "rebroadcast_on_urgency_flip",
        "advance_duty_union_enabled",
    ):
        return getattr(view, key)
    if key in ("reconfirm_quiet_hours_start", "reconfirm_quiet_hours_end"):
        return getattr(view, key)
    return getattr(view, key)


def _rows_to_value_json(key: str, view: DispatchPolicyView) -> Any:
    val = _dispatch_json_value(key, view)
    if key in ("reconfirm_quiet_hours_start", "reconfirm_quiet_hours_end"):
        return json.loads(_hhmm_to_json(str(val)))
    if isinstance(val, bool):
        return val
    return int(val)


async def fetch_dispatch_policy(db: AsyncSession) -> DispatchPolicyView:
    rows = (
        await db.execute(
            text(
                "SELECT key, value_json, updated_at FROM platform_settings "
                "WHERE key = ANY(:keys)"
            ),
            {"keys": list(ADMIN_DISPATCH_POLICY_KEYS)},
        )
    ).mappings().all()
    by_key: dict[str, Any] = {}
    updated_at: dt.datetime | None = None
    for row in rows:
        by_key[row["key"]] = row["value_json"]
        ts = row.get("updated_at")
        if ts is not None and (updated_at is None or ts > updated_at):
            updated_at = ts

    launch: LaunchDispatchSettings = _settings_from_rows(by_key)
    return DispatchPolicyView(
        min_booking_lead_hours=launch.min_booking_lead_hours,
        instant_lead_hours=launch.instant_lead_hours,
        instant_dispatch_minutes=launch.instant_dispatch_minutes,
        advance_dispatch_start_hours=launch.advance_dispatch_start_hours,
        advance_dispatch_fail_hours=launch.advance_dispatch_fail_hours,
        reoffer_cooldown_minutes=launch.reoffer_cooldown_minutes,
        dispatch_buffer_minutes=launch.dispatch_buffer_minutes,
        immediate_dispatch_on_payment=launch.immediate_dispatch_on_payment,
        instant_offer_ttl_seconds=launch.instant_offer_ttl_seconds,
        advance_offer_ttl_hours=launch.advance_offer_ttl_hours,
        max_live_advance_offers_per_pujari=launch.max_live_advance_offers_per_pujari,
        rm_escalation_hours_no_accept=launch.rm_escalation_hours_no_accept,
        rm_escalation_t24_hours=launch.rm_escalation_t24_hours,
        max_offer_rounds=launch.max_offer_rounds,
        urgency_escalation_lead_hours=launch.urgency_escalation_lead_hours,
        escalated_offer_ttl_seconds=launch.escalated_offer_ttl_seconds,
        rebroadcast_on_urgency_flip=launch.rebroadcast_on_urgency_flip,
        advance_duty_stale_hours=launch.advance_duty_stale_hours,
        advance_duty_union_enabled=launch.advance_duty_union_enabled,
        night_bookings_enabled=_bool_setting(by_key.get("night_bookings_enabled"), False),
        reconfirm_lead_hours=_int_setting(by_key.get("reconfirm_lead_hours"), 24),
        reconfirm_ping_hours_before_slot=_int_setting(
            by_key.get("reconfirm_ping_hours_before_slot"), 24
        ),
        reconfirm_quiet_hours_start=_hhmm_from_row(
            by_key.get("reconfirm_quiet_hours_start"), dt.time(22, 0)
        ),
        reconfirm_quiet_hours_end=_hhmm_from_row(
            by_key.get("reconfirm_quiet_hours_end"), dt.time(8, 0)
        ),
        updated_at=str(updated_at) if updated_at else None,
    )


async def persist_dispatch_policy(db: AsyncSession, view: DispatchPolicyView) -> DispatchPolicyView:
    _validate_policy(view)
    for key in ADMIN_DISPATCH_POLICY_KEYS:
        value_json = _rows_to_value_json(key, view)
        await db.execute(
            text(
                """
                INSERT INTO platform_settings (key, value_json, updated_at)
                VALUES (:key, CAST(:vj AS jsonb), now())
                ON CONFLICT (key) DO UPDATE SET
                    value_json = CAST(:vj AS jsonb),
                    updated_at = now()
                """
            ),
            {"key": key, "vj": json.dumps(value_json)},
        )
    return await fetch_dispatch_policy(db)