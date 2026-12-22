"""Partner duty_on — heartbeat, logout, dispatch union (Phase 0)."""
from __future__ import annotations

import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.v1.endpoints.pujaris import Heartbeat, go_offline, heartbeat
from app.core.dependencies import Principal
from app.services.dispatch_launch import (
    LaunchDispatchSettings,
    _settings_from_rows,
    dispatch_live_candidates,
)
from app.workers.dispatch import broadcast_booking, expand_booking
from tests.test_inbox_cap import (
    ADDRESS,
    CUSTOMER,
    PUJA,
    _clear_presence,
    _ensure_pujari_dispatch_ready,
    _reset_dispatch_presence_state,
    _unique_slot_time,
)

_MIGRATION_044 = (
    Path(__file__).resolve().parents[1] / "spec/db/migration_044.sql"
).read_text(encoding="utf-8")

PUJARI_USER = "bbbbbbbb-0000-0000-0000-000000000001"


class _FakeSyncRedis:
    def __init__(self) -> None:
        self._data: dict[str, bytes] = {}

    def set(self, key, val, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self._data:
            return False
        self._data[key] = val if isinstance(val, bytes) else str(val).encode()
        return True

    def mget(self, keys: list) -> list:
        return [self._data.get(k) for k in keys]

    def delete(self, *keys: str) -> int:
        n = 0
        for k in keys:
            if k in self._data:
                del self._data[k]
                n += 1
        return n

    def eval(self, _script, _numkeys: int, key: str, token: str) -> int:
        stored = self._data.get(key)
        if stored is None:
            return 0
        want = token if isinstance(token, bytes) else str(token).encode()
        if stored == want:
            del self._data[key]
            return 1
        return 0


@pytest.fixture(autouse=True)
def _patch_sync_redis():
    fake = _FakeSyncRedis()
    with (
        patch("app.workers.dispatch._redis", return_value=fake),
        patch("app.workers.redis_sync.get_sync_redis", return_value=fake),
        patch("app.workers.dispatch.celery_app.send_task"),
    ):
        yield fake


@pytest.fixture(autouse=True)
async def _migration_044_applied(session):
    await session.execute(text(_MIGRATION_044))
    await session.commit()


@pytest.fixture(autouse=True)
async def _high_advance_inbox_cap(session):
    """Avoid inbox-cap flakes when rerunning the module on one DB."""
    await session.execute(
        text(
            """
            INSERT INTO platform_settings (key, value_json, updated_at)
            VALUES ('max_live_advance_offers_per_pujari', '1000'::jsonb, now())
            ON CONFLICT (key) DO UPDATE
            SET value_json = '1000'::jsonb, updated_at = now()
            """
        )
    )
    await session.commit()


def _principal(uid: uuid.UUID | None = None) -> Principal:
    return Principal(
        user_id=uid or uuid.UUID(PUJARI_USER),
        app_context="pujari",
        roles=(),
    )


async def _enable_duty_union(session) -> None:
    await session.execute(
        text(
            """
            INSERT INTO platform_settings (key, value_json, updated_at)
            VALUES ('advance_duty_union_enabled', 'true'::jsonb, now())
            ON CONFLICT (key) DO UPDATE SET value_json = 'true'::jsonb, updated_at = now()
            """
        )
    )
    await session.commit()


async def _set_pujari_duty(session, pujari_id: str, *, on: bool, seen_hours_ago: float = 0) -> None:
    if seen_hours_ago:
        await session.execute(
            text(
                """
                UPDATE pujaris
                SET duty_on = :on,
                    duty_last_seen_at = now() - (:hrs || ' hours')::interval
                WHERE id = :pid
                """
            ),
            {"on": on, "pid": pujari_id, "hrs": seen_hours_ago},
        )
    else:
        await session.execute(
            text(
                """
                UPDATE pujaris
                SET duty_on = :on, duty_last_seen_at = now()
                WHERE id = :pid
                """
            ),
            {"on": on, "pid": pujari_id},
        )
    await session.commit()


async def _insert_advance_booking(session, uniq, *, escalated: bool = False) -> str:
    bid = uniq.id()
    slot_time = _unique_slot_time(uniq)
    await session.execute(
        text(
            """
            INSERT INTO bookings (
                id, user_id, puja_id, address_id, status_id, cancellation_policy_id,
                scheduled_date, scheduled_time, duration_minutes, total_amount,
                amount_due_online, amount_due_offline, payment_mode, paid_at,
                dispatch_mode, booking_class, created_at, updated_at
            ) VALUES (
                :bid, :uid, :puja, :addr,
                (SELECT id FROM status_types WHERE domain='booking' AND code='requested'),
                (SELECT id FROM cancellation_policies WHERE name='standard'),
                :d, CAST(:t AS time), 90, 2100, 2100, 0, 'full_online', now(), 'broadcast',
                'advance', now(), now()
            )
            """
        ),
        {"bid": bid, "uid": CUSTOMER, "puja": PUJA, "addr": ADDRESS, "d": uniq.date, "t": slot_time},
    )
    esc = "now()" if escalated else "NULL"
    await session.execute(
        text(
            f"""
            INSERT INTO booking_dispatch_state (
                booking_id, dispatch_starts_at, dispatch_deadline, urgency_escalated_at
            ) VALUES (
                :bid, now() - interval '1 minute', now() + interval '3 hours',
                {esc}
            )
            """
        ),
        {"bid": bid},
    )
    await session.commit()
    return bid


def test_advance_duty_union_enabled_parsing():
    assert (
        _settings_from_rows({"advance_duty_union_enabled": False}).advance_duty_union_enabled
        is False
    )
    assert (
        _settings_from_rows({"advance_duty_union_enabled": "false"}).advance_duty_union_enabled
        is False
    )
    assert _settings_from_rows({}).advance_duty_union_enabled is False
    assert (
        _settings_from_rows({"advance_duty_union_enabled": True}).advance_duty_union_enabled
        is True
    )


def test_dispatch_live_candidates_union_off_no_db_query():
    cur = MagicMock()
    r = MagicMock()
    r.mget.return_value = [None, b"1"]
    settings = LaunchDispatchSettings(advance_duty_union_enabled=False)
    live, extra, redis_live = dispatch_live_candidates(
        cur, r, ["a", "b"], settings, "advance"
    )
    assert extra == 0
    assert len(live) == 1
    cur.execute.assert_not_called()


@pytest.mark.asyncio
async def test_heartbeat_throttles_duty_last_seen_within_five_minutes(session, seed):
    pid = (
        await session.execute(
            text("SELECT id FROM pujaris WHERE user_id = :u"),
            {"u": PUJARI_USER},
        )
    ).scalar_one()
    await session.execute(
        text(
            "UPDATE pujaris SET duty_on = false, duty_last_seen_at = NULL WHERE id = :pid"
        ),
        {"pid": str(pid)},
    )
    await session.commit()

    hb_patches = (
        patch(
            "app.api.v1.endpoints.pujaris.assert_fy_pan_gate_allowed",
            new_callable=AsyncMock,
        ),
        patch("app.api.v1.endpoints.pujaris.redis_get", new_callable=AsyncMock, return_value=b"1"),
        patch("app.api.v1.endpoints.pujaris.redis_set", new_callable=AsyncMock),
        patch("app.api.v1.endpoints.pujaris.post_commit.enqueue_celery_task"),
    )
    with hb_patches[0], hb_patches[1], hb_patches[2], hb_patches[3]:
        await heartbeat(body=Heartbeat(), p=_principal(), db=session)
    await session.commit()
    seen1 = (
        await session.execute(
            text("SELECT duty_last_seen_at FROM pujaris WHERE id = :pid"),
            {"pid": str(pid)},
        )
    ).scalar_one()
    assert seen1 is not None

    with hb_patches[0], hb_patches[1], hb_patches[2], hb_patches[3]:
        await heartbeat(body=Heartbeat(), p=_principal(), db=session)
    await session.commit()
    seen2 = (
        await session.execute(
            text("SELECT duty_last_seen_at FROM pujaris WHERE id = :pid"),
            {"pid": str(pid)},
        )
    ).scalar_one()
    assert seen2 == seen1


@pytest.mark.asyncio
async def test_heartbeat_gate_blocked_persists_duty_off(session, engine, seed):
    pid = (
        await session.execute(
            text("SELECT id FROM pujaris WHERE user_id = :u"),
            {"u": PUJARI_USER},
        )
    ).scalar_one()
    await session.execute(
        text("UPDATE pujaris SET duty_on = true WHERE id = :pid"),
        {"pid": str(pid)},
    )
    await session.commit()

    with (
        patch(
            "app.api.v1.endpoints.pujaris.assert_fy_pan_gate_allowed",
            new_callable=AsyncMock,
        ) as mock_gate,
        patch("app.api.v1.endpoints.pujaris.redis_get", new_callable=AsyncMock),
        patch("app.api.v1.endpoints.pujaris.redis_set", new_callable=AsyncMock),
    ):
        mock_gate.side_effect = HTTPException(
            422,
            detail={"code": "fy_pan_gate_blocked", "message": "blocked"},
        )
        resp = await heartbeat(body=Heartbeat(), p=_principal(), db=session)

    assert isinstance(resp, JSONResponse)
    assert resp.status_code == 422
    await session.commit()

    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as fresh:
        duty_on = (
            await fresh.execute(
                text("SELECT duty_on FROM pujaris WHERE id = :pid"),
                {"pid": str(pid)},
            )
        ).scalar_one()
    assert duty_on is False


@pytest.mark.asyncio
async def test_go_offline_clears_duty_on(session, seed):
    pid = (
        await session.execute(
            text("SELECT id FROM pujaris WHERE user_id = :u"),
            {"u": PUJARI_USER},
        )
    ).scalar_one()
    await session.execute(
        text("UPDATE pujaris SET duty_on = true WHERE id = :pid"),
        {"pid": str(pid)},
    )
    await session.commit()
    with patch("app.api.v1.endpoints.pujaris.redis_delete", new_callable=AsyncMock):
        await go_offline(p=_principal(), db=session)
    duty_on = (
        await session.execute(
            text("SELECT duty_on FROM pujaris WHERE id = :pid"),
            {"pid": str(pid)},
        )
    ).scalar_one()
    assert duty_on is False


@pytest.mark.asyncio
async def test_advance_offer_via_duty_without_redis(session, seed, uniq):
    await _reset_dispatch_presence_state(session)
    p1, _ = await _ensure_pujari_dispatch_ready(session)
    await _enable_duty_union(session)
    await _set_pujari_duty(session, p1, on=True)
    _clear_presence(p1)

    bid = await _insert_advance_booking(session, uniq)
    result = broadcast_booking(bid)
    assert result.get("offers", 0) >= 1
    row = (
        await session.execute(
            text(
                """
                SELECT 1 FROM booking_assignments
                WHERE booking_id = :bid AND pujari_id = :pid AND responded_at IS NULL
                """
            ),
            {"bid": bid, "pid": p1},
        )
    ).scalar_one_or_none()
    assert row is not None


@pytest.mark.asyncio
async def test_escalated_expand_via_duty_without_redis(session, seed, uniq):
    await _reset_dispatch_presence_state(session)
    p1, _ = await _ensure_pujari_dispatch_ready(session)
    await _enable_duty_union(session)
    await _set_pujari_duty(session, p1, on=True)
    _clear_presence(p1)

    bid = await _insert_advance_booking(session, uniq, escalated=True)
    result = expand_booking(bid, "test_escalated_duty")
    assert result.get("offers", 0) >= 1


@pytest.mark.asyncio
async def test_instant_booking_ignores_duty_without_redis(session, seed, uniq):
    await _reset_dispatch_presence_state(session)
    p1, _ = await _ensure_pujari_dispatch_ready(session)
    await _enable_duty_union(session)
    await _set_pujari_duty(session, p1, on=True)
    _clear_presence(p1)

    bid = uniq.id()
    slot_time = _unique_slot_time(uniq)
    await session.execute(
        text(
            """
            INSERT INTO bookings (
                id, user_id, puja_id, address_id, status_id, cancellation_policy_id,
                scheduled_date, scheduled_time, duration_minutes, total_amount,
                amount_due_online, amount_due_offline, payment_mode, paid_at,
                dispatch_mode, booking_class, created_at, updated_at
            ) VALUES (
                :bid, :uid, :puja, :addr,
                (SELECT id FROM status_types WHERE domain='booking' AND code='requested'),
                (SELECT id FROM cancellation_policies WHERE name='standard'),
                :d, CAST(:t AS time), 90, 2100, 2100, 0, 'full_online', now(), 'broadcast',
                'instant', now(), now()
            )
            """
        ),
        {"bid": bid, "uid": CUSTOMER, "puja": PUJA, "addr": ADDRESS, "d": uniq.date, "t": slot_time},
    )
    await session.execute(
        text(
            """
            INSERT INTO booking_dispatch_state (booking_id, dispatch_starts_at, dispatch_deadline)
            VALUES (:bid, now() - interval '1 minute', now() + interval '3 hours')
            """
        ),
        {"bid": bid},
    )
    await session.commit()

    result = broadcast_booking(bid)
    offers = result.get("offers", 0)
    if offers:
        pytest.fail("instant dispatch should not use duty union")
    row = (
        await session.execute(
            text(
                """
                SELECT 1 FROM booking_assignments
                WHERE booking_id = :bid AND pujari_id = :pid AND responded_at IS NULL
                """
            ),
            {"bid": bid, "pid": p1},
        )
    ).scalar_one_or_none()
    assert row is None


@pytest.mark.asyncio
async def test_stale_duty_excluded(session, seed, uniq):
    await _reset_dispatch_presence_state(session)
    p1, _ = await _ensure_pujari_dispatch_ready(session)
    await _enable_duty_union(session)
    await _set_pujari_duty(session, p1, on=True, seen_hours_ago=7)
    _clear_presence(p1)

    bid = await _insert_advance_booking(session, uniq)
    result = broadcast_booking(bid)
    assert result.get("offers", 0) == 0


@pytest.mark.asyncio
async def test_union_disabled_behaves_like_redis_only(session, seed, uniq):
    await _reset_dispatch_presence_state(session)
    p1, _ = await _ensure_pujari_dispatch_ready(session)
    await session.execute(
        text(
            """
            INSERT INTO platform_settings (key, value_json, updated_at)
            VALUES ('advance_duty_union_enabled', 'false'::jsonb, now())
            ON CONFLICT (key) DO UPDATE SET value_json = 'false'::jsonb
            """
        )
    )
    await _set_pujari_duty(session, p1, on=True)
    _clear_presence(p1)

    bid = await _insert_advance_booking(session, uniq)
    result = broadcast_booking(bid)
    assert result.get("offers", 0) == 0