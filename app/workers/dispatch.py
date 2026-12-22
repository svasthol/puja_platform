"""
Dispatch worker — broadcast_booking / rebroadcast_booking / direct_dispatch
(spec DISPATCH_FLOW — launch: citywide + deferred windows + status-aware re-offer).

Idempotency, layered:
  1. Redis dispatch lock: SET dispatch_lock:{booking_id} 1 NX EX 60. Not acquired
     -> another worker owns this booking; exit.
  2. fresh=True reset runs UNDER the lock, before round CAS.
  3. DB compare-and-set on booking_dispatch_state.round. Zero rows -> this round
     already ran (duplicate task delivery); exit.
  4. ux_booking_assignments_one_live makes duplicate live offers impossible.

Launch exhaustion is time-based (dispatch_deadline). `round` counts only rounds that sent
at least one offer; the optional platform cap `max_offer_rounds` (0 = off) fails the booking
once that many offer rounds have lapsed. The legacy per-row `max_rounds` column is Phase 2 geo.
"""
from __future__ import annotations

from decimal import Decimal

import structlog

from app.services.dispatch_launch import (
    effective_offer_mode,
    ensure_dispatch_windows,
    filter_candidates_inbox_cap,
    dispatch_live_candidates,
    launch_eligibility_sql,
    load_dispatch_settings,
    load_quiet_hours,
    offer_expires_interval,
    slot_datetime,
)
from app.services.escalated_delivery import (
    compute_escalated_offer_expires_at,
    escalated_delivery_policy,
)
from app.workers.celery_app import celery_app
from app.core.redis_keys import presence_redis_key
from app.workers.redis_sync import namespaced_key, new_lock_token, release_lock
from app.workers.sweep import get_connection

log = structlog.get_logger("dispatch")

RADIUS_SCHEDULE = {1: 3.0, 2: 6.0, 3: 10.0, 4: 15.0}
_ROUND_COLUMN_MAX = 32767  # booking_dispatch_state.round is SMALLINT


def _status_id(cur, domain: str, code: str) -> int:
    cur.execute(
        "SELECT id FROM status_types WHERE domain=%s AND code=%s", (domain, code)
    )
    row = cur.fetchone()
    if row is None:
        raise RuntimeError(f"Seed data missing: status_types({domain},{code})")
    return row[0]


def _redis():
    from app.workers.redis_sync import get_sync_redis

    return get_sync_redis()


def _ensure_dispatch_state(cur, booking_id: str) -> None:
    cur.execute(
        "INSERT INTO booking_dispatch_state (booking_id) VALUES (%s) "
        "ON CONFLICT (booking_id) DO NOTHING",
        (booking_id,),
    )


def _dispatchable_row(cur, booking_id: str, *, for_share: bool) -> tuple | None:
    lock = " FOR SHARE OF b" if for_share else ""
    cur.execute(
        f"""
        SELECT st.code, b.paid_at, b.pujari_id, b.cancelled_at
        FROM bookings b
        JOIN status_types st ON st.id = b.status_id
        WHERE b.id = %s{lock}
        """,
        (booking_id,),
    )
    return cur.fetchone()


def _skip_if_not_dispatchable(cur, booking_id: str, *, for_share: bool = False) -> dict | None:
    row = _dispatchable_row(cur, booking_id, for_share=for_share)
    if row is None:
        log.info("dispatch_skipped_missing_booking", booking_id=booking_id)
        return {"skipped": "booking_missing"}
    code, paid_at, pujari_id, cancelled_at = row
    if (
        code != "requested"
        or paid_at is None
        or pujari_id is not None
        or cancelled_at is not None
    ):
        log.info(
            "dispatch_skipped_not_dispatchable",
            booking_id=booking_id,
            status=code,
            paid=bool(paid_at),
        )
        return {"skipped": "not_dispatchable"}
    return None


def _has_live_offer(cur, booking_id: str) -> bool:
    cur.execute(
        """
        SELECT 1 FROM booking_assignments ba
        JOIN status_types st ON st.id = ba.status_id
        WHERE ba.booking_id = %s
          AND st.domain = 'assignment' AND st.code = 'offered'
          AND ba.responded_at IS NULL
          AND ba.expires_at > now()
        LIMIT 1
        """,
        (booking_id,),
    )
    return cur.fetchone() is not None


def _reset_dispatch_state_if_fresh(cur, booking_id: str, *, fresh: bool) -> None:
    if not fresh:
        return
    cur.execute(
        "UPDATE booking_dispatch_state "
        "SET round=0, radius_km=3.0, exhausted_at=NULL, last_dispatched=NULL "
        "WHERE booking_id=%s",
        (booking_id,),
    )


def exhaust_booking_no_pujari(cur, conn, booking_id: str) -> dict:
    """Past dispatch_deadline or manual exhaustion -> failed_no_pujari + refund."""
    failed_id = _status_id(cur, "booking", "failed_no_pujari")
    cur.execute(
        "UPDATE bookings SET status_id=%s, cancelled_at=now(), updated_at=now() "
        "WHERE id=%s AND pujari_id IS NULL AND cancelled_at IS NULL",
        (failed_id, booking_id),
    )
    if cur.rowcount == 0:
        conn.rollback()
        return {"skipped": "already_resolved"}
    cur.execute(
        "UPDATE booking_dispatch_state SET exhausted_at=now() WHERE booking_id=%s",
        (booking_id,),
    )
    cur.execute(
        "INSERT INTO booking_status_history (id,booking_id,status_id,changed_by,changed_at) "
        "VALUES (gen_random_uuid(), %s, %s, NULL, now())",
        (booking_id, failed_id),
    )

    refund_manual_review = False
    cur.execute(
        """
        SELECT p.id,
               p.amount,
               CASE
                 WHEN b.payment_mode = 'booking_fee' THEN b.booking_fee
                 ELSE b.amount_due_online
               END AS platform_fee,
               COALESCE(SUM(r.amount) FILTER (WHERE r.status = 'succeeded'), 0) AS succeeded,
               COALESCE(SUM(r.amount) FILTER (
                   WHERE r.status IN ('pending', 'processing')
               ), 0) AS in_flight
        FROM bookings b
        JOIN payments p ON p.booking_id = b.id AND p.status = 'success'
        LEFT JOIN refunds r ON r.payment_id = p.id
        WHERE b.id = %s
        GROUP BY p.id, p.amount, b.payment_mode, b.booking_fee, b.amount_due_online
        """,
        (booking_id,),
    )
    pay_row = cur.fetchone()
    if pay_row is not None:
        _pay_id, pay_amount, platform_fee, succeeded, in_flight = pay_row
        refundable = Decimal(str(pay_amount)) - Decimal(str(succeeded)) - Decimal(
            str(in_flight)
        )
        fee_due = Decimal(str(platform_fee or 0))
        if refundable > 0 and fee_due > 0:
            refund_amount = min(fee_due, refundable)
            cur.execute("SAVEPOINT exhaust_no_pujari_refund")
            try:
                cur.execute(
                    """
                    INSERT INTO refunds (id, payment_id, booking_id, amount, reason, status,
                                         attempt_count, next_attempt_at, created_at)
                    VALUES (gen_random_uuid(), %s, %s, %s, 'no_pujari', 'pending',
                            0, now(), now())
                    ON CONFLICT DO NOTHING
                    """,
                    (str(_pay_id), booking_id, refund_amount),
                )
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT exhaust_no_pujari_refund")
                refund_manual_review = True
                log.exception(
                    "dispatch_exhaust_refund_insert_failed", booking_id=booking_id
                )

    conn.commit()
    log.info("dispatch_exhausted", booking_id=booking_id)
    from app.monitoring.emit import AlertCandidate, record_ops_alert_sync
    from app.monitoring.registry import AlertType

    record_ops_alert_sync(
        conn,
        AlertCandidate(
            alert_type=AlertType.DISPATCH_EXHAUSTED,
            subject_id=booking_id,
            payload={"booking_id": booking_id, "status": "failed_no_pujari"},
        ),
    )
    if refund_manual_review:
        record_ops_alert_sync(
            conn,
            AlertCandidate(
                alert_type=AlertType.EXHAUST_REFUND_MANUAL_REVIEW,
                subject_id=booking_id,
                payload={
                    "booking_id": booking_id,
                    "status": "failed_no_pujari",
                    "reason": "no_pujari_refund_insert_failed",
                },
            ),
        )
    celery_app.send_task("app.workers.notifications.notify_no_pujari", args=[booking_id])
    return {"status": "failed_no_pujari"}


def _dispatch_round(booking_id: str, *, fresh: bool = False) -> dict:
    r = _redis()
    lock_key = namespaced_key(f"dispatch_lock:{booking_id}")
    lock_token = new_lock_token()
    if not r.set(lock_key, lock_token, nx=True, ex=60):
        log.info("dispatch_skipped_locked", booking_id=booking_id)
        return {"skipped": "locked"}

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            skip = _skip_if_not_dispatchable(cur, booking_id)
            if skip:
                conn.rollback()
                return skip
            settings = load_dispatch_settings(cur)
            _ensure_dispatch_state(cur, booking_id)
            _reset_dispatch_state_if_fresh(cur, booking_id, fresh=fresh)
            (
                starts_at,
                deadline,
                scheduled_date,
                scheduled_time,
                booking_class,
                urgency_escalated_at,
            ) = ensure_dispatch_windows(cur, booking_id, settings)
            offer_mode = effective_offer_mode(booking_class, urgency_escalated_at)
            conn.commit()

            cur.execute("SELECT now()")
            now_db = cur.fetchone()[0]
            if starts_at > now_db:
                log.info("dispatch_deferred", booking_id=booking_id, starts_at=str(starts_at))
                return {"skipped": "deferred", "dispatch_starts_at": str(starts_at)}
            if deadline <= now_db:
                return exhaust_booking_no_pujari(cur, conn, booking_id)

            cur.execute(
                "SELECT round, radius_km FROM booking_dispatch_state WHERE booking_id=%s",
                (booking_id,),
            )
            row = cur.fetchone()
            if row is None:
                return {"error": "no_dispatch_state"}
            expected, prior_radius = row[0], row[1]
            max_rounds = settings.max_offer_rounds
            if max_rounds and expected >= max_rounds:
                if _has_live_offer(cur, booking_id):
                    conn.rollback()
                    return {"skipped": "live_offer_pending"}
                log.info(
                    "dispatch_round_cap_reached",
                    booking_id=booking_id,
                    round=expected,
                    max_offer_rounds=max_rounds,
                )
                return exhaust_booking_no_pujari(cur, conn, booking_id)

            next_round = min(expected + 1, _ROUND_COLUMN_MAX)
            radius = RADIUS_SCHEDULE.get(next_round, 15.0)

            cur.execute(
                "UPDATE booking_dispatch_state SET round=%s, radius_km=%s, last_dispatched=now() "
                "WHERE booking_id=%s AND round=%s",
                (next_round, radius, booking_id, expected),
            )
            if cur.rowcount == 0:
                conn.rollback()
                log.info("dispatch_round_already_ran", booking_id=booking_id, round=next_round)
                return {"skipped": "round_cas"}

            offered_id = _status_id(cur, "assignment", "offered")
            eligibility = launch_eligibility_sql(settings)
            cur.execute(eligibility, (booking_id,))
            candidates = [c[0] for c in cur.fetchall()]

            inbox_capped = 0
            if offer_mode == "advance":
                candidates, inbox_capped = filter_candidates_inbox_cap(
                    cur,
                    candidates,
                    settings.max_live_advance_offers_per_pujari,
                )

            live = []
            live_via_duty_on = 0
            redis_live: list = []
            if candidates:
                live, live_via_duty_on, redis_live = dispatch_live_candidates(
                    cur, r, candidates, settings, offer_mode
                )

            if not redis_live and candidates:
                cur.execute("SELECT id FROM pujaris WHERE is_online = true")
                online_ids = [str(row[0]) for row in cur.fetchall()]
                cand_set = {str(c) for c in candidates}
                redis_online: list[str] = []
                if online_ids:
                    okeys = [presence_redis_key(pid) for pid in online_ids]
                    ovals = r.mget(okeys)
                    redis_online = [
                        pid for pid, val in zip(online_ids, ovals) if val is not None
                    ]
                overlap = [pid for pid in redis_online if pid in cand_set]
                if redis_online and not overlap:
                    log.warning(
                        "dispatch_online_pujari_not_in_candidate_pool",
                        booking_id=booking_id,
                        candidates=len(candidates),
                        redis_online=len(redis_online),
                        hint="pujari needs pujari_pricing for this puja, service area, "
                        "and availability covering the booked slot",
                    )
                elif not redis_online:
                    log.info(
                        "dispatch_no_redis_presence",
                        booking_id=booking_id,
                        candidates=len(candidates),
                        hint="no pujari heartbeat keys in Redis at dispatch time",
                    )

            skip = _skip_if_not_dispatchable(cur, booking_id, for_share=True)
            if skip:
                conn.rollback()
                return skip

            inserted = 0
            offer_ttl = offer_expires_interval(
                booking_class, settings, urgency_escalated_at=urgency_escalated_at
            )
            quiet_start, quiet_end = load_quiet_hours(cur)
            cur.execute("SELECT now()")
            now_db = cur.fetchone()[0]
            if offer_mode == "escalated":
                tz = slot_datetime(scheduled_date, scheduled_time).tzinfo
                now_local = (
                    now_db.replace(tzinfo=tz)
                    if now_db.tzinfo is None
                    else now_db.astimezone(tz)
                )
                dl_local = (
                    deadline.replace(tzinfo=tz)
                    if deadline.tzinfo is None
                    else deadline.astimezone(tz)
                )
                esc_policy = escalated_delivery_policy(
                    now_local,
                    quiet_start=quiet_start,
                    quiet_end=quiet_end,
                    dispatch_deadline=dl_local,
                )
            for pujari_id in live:
                try:
                    cur.execute("SAVEPOINT dispatch_offer_insert")
                    if offer_mode == "escalated":
                        exp = compute_escalated_offer_expires_at(
                            now_local,
                            esc_policy,
                            quiet_end=quiet_end,
                            escalated_ttl_seconds=settings.escalated_offer_ttl_seconds,
                            dispatch_deadline=dl_local,
                        )
                        cur.execute(
                            "INSERT INTO booking_assignments "
                            "(id, booking_id, pujari_id, status_id, offered_at, expires_at) "
                            "VALUES (gen_random_uuid(), %s, %s, %s, now(), %s)",
                            (booking_id, pujari_id, offered_id, exp),
                        )
                    else:
                        cur.execute(
                            "INSERT INTO booking_assignments "
                            "(id, booking_id, pujari_id, status_id, offered_at, expires_at) "
                            f"VALUES (gen_random_uuid(), %s, %s, %s, now(), now() + interval '{offer_ttl}')",
                            (booking_id, pujari_id, offered_id),
                        )
                    cur.execute("RELEASE SAVEPOINT dispatch_offer_insert")
                    inserted += 1
                except Exception:
                    cur.execute("ROLLBACK TO SAVEPOINT dispatch_offer_insert")
                    continue
            if not inserted:
                cur.execute(
                    "UPDATE booking_dispatch_state SET round=%s, radius_km=%s WHERE booking_id=%s",
                    (expected, prior_radius, booking_id),
                )
            stored_round = next_round if inserted else expected
            conn.commit()
            log.info(
                "dispatch_round_done",
                booking_id=booking_id,
                round=stored_round,
                offers=inserted,
                candidates=len(candidates),
                live=len(live),
                live_via_duty_on=live_via_duty_on,
                fresh=fresh,
                inbox_capped=inbox_capped,
            )

            if inserted:
                celery_app.send_task(
                    "app.workers.notifications.notify_offers", args=[booking_id]
                )
            return {"round": stored_round, "offers": inserted}
    finally:
        conn.close()
        release_lock(r, lock_key, lock_token)


def _direct_dispatch(booking_id: str) -> dict:
    """Single offer to intended_pujari_id, 10 min expiry (direct dispatch mode)."""
    r = _redis()
    lock_key = namespaced_key(f"dispatch_lock:{booking_id}")
    lock_token = new_lock_token()
    if not r.set(lock_key, lock_token, nx=True, ex=60):
        log.info("direct_dispatch_skipped_locked", booking_id=booking_id)
        return {"skipped": "locked"}

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            skip = _skip_if_not_dispatchable(cur, booking_id)
            if skip:
                conn.rollback()
                return skip
            cur.execute(
                """
                SELECT b.intended_pujari_id, b.puja_id, pj.verification_status
                FROM bookings b
                LEFT JOIN pujaris pj ON pj.id = b.intended_pujari_id
                WHERE b.id = %s AND b.cancelled_at IS NULL
                """,
                (booking_id,),
            )
            row = cur.fetchone()
            if row is None or row[0] is None:
                log.info("direct_dispatch_no_intended", booking_id=booking_id)
                return {"skipped": "no_intended_pujari"}
            intended_id, puja_id, verification = row
            if verification != "verified":
                return {"skipped": "pujari_not_verified"}

            cur.execute(
                "SELECT 1 FROM pujari_pricing WHERE pujari_id=%s AND puja_id=%s",
                (intended_id, puja_id),
            )
            if cur.fetchone() is None:
                return {"skipped": "no_pricing_row"}

            offered_id = _status_id(cur, "assignment", "offered")
            try:
                cur.execute(
                    "INSERT INTO booking_assignments "
                    "(id, booking_id, pujari_id, status_id, offered_at, expires_at) "
                    "VALUES (gen_random_uuid(), %s, %s, %s, now(), now() + interval '10 minutes')",
                    (booking_id, intended_id, offered_id),
                )
            except Exception:
                conn.rollback()
                log.info("direct_dispatch_offer_exists", booking_id=booking_id)
                return {"skipped": "offer_already_live"}
            conn.commit()
            log.info("direct_dispatch_done", booking_id=booking_id, pujari_id=str(intended_id))
            celery_app.send_task(
                "app.workers.notifications.notify_offers", args=[booking_id]
            )
            return {"status": "direct_offer", "pujari_id": str(intended_id)}
    finally:
        conn.close()
        release_lock(r, lock_key, lock_token)


@celery_app.task(name="app.workers.dispatch.broadcast_booking")
def broadcast_booking(booking_id: str) -> dict:
    return _dispatch_round(booking_id, fresh=False)


@celery_app.task(name="app.workers.dispatch.rebroadcast_booking")
def rebroadcast_booking(booking_id: str, fresh: bool = False) -> dict:
    return _dispatch_round(booking_id, fresh=fresh)


@celery_app.task(name="app.workers.dispatch.direct_dispatch")
def direct_dispatch(booking_id: str) -> dict:
    return _direct_dispatch(booking_id)


def _insert_live_offers(
    cur,
    *,
    booking_id: str,
    offered_id: int,
    live: list,
    booking_class: str,
    urgency_escalated_at,
    settings,
    scheduled_date,
    scheduled_time,
    deadline,
) -> tuple[int, list[str]]:
    """Shared insert path for dispatch round and expand (B8). Returns count + pujari ids inserted."""
    offer_mode = effective_offer_mode(booking_class, urgency_escalated_at)
    offer_ttl = offer_expires_interval(
        booking_class, settings, urgency_escalated_at=urgency_escalated_at
    )
    quiet_start, quiet_end = load_quiet_hours(cur)
    cur.execute("SELECT now()")
    now_db = cur.fetchone()[0]
    inserted = 0
    inserted_pujari_ids: list[str] = []
    if offer_mode == "escalated":
        tz = slot_datetime(scheduled_date, scheduled_time).tzinfo
        now_local = (
            now_db.replace(tzinfo=tz) if now_db.tzinfo is None else now_db.astimezone(tz)
        )
        dl_local = (
            deadline.replace(tzinfo=tz)
            if deadline.tzinfo is None
            else deadline.astimezone(tz)
        )
        esc_policy = escalated_delivery_policy(
            now_local,
            quiet_start=quiet_start,
            quiet_end=quiet_end,
            dispatch_deadline=dl_local,
        )
    for pujari_id in live:
        try:
            cur.execute("SAVEPOINT dispatch_offer_insert")
            if offer_mode == "escalated":
                exp = compute_escalated_offer_expires_at(
                    now_local,
                    esc_policy,
                    quiet_end=quiet_end,
                    escalated_ttl_seconds=settings.escalated_offer_ttl_seconds,
                    dispatch_deadline=dl_local,
                )
                cur.execute(
                    "INSERT INTO booking_assignments "
                    "(id, booking_id, pujari_id, status_id, offered_at, expires_at) "
                    "VALUES (gen_random_uuid(), %s, %s, %s, now(), %s)",
                    (booking_id, pujari_id, offered_id, exp),
                )
            else:
                cur.execute(
                    "INSERT INTO booking_assignments "
                    "(id, booking_id, pujari_id, status_id, offered_at, expires_at) "
                    f"VALUES (gen_random_uuid(), %s, %s, %s, now(), now() + interval '{offer_ttl}')",
                    (booking_id, pujari_id, offered_id),
                )
            cur.execute("RELEASE SAVEPOINT dispatch_offer_insert")
            inserted += 1
            inserted_pujari_ids.append(str(pujari_id))
        except Exception:
            cur.execute("ROLLBACK TO SAVEPOINT dispatch_offer_insert")
            continue
    return inserted, inserted_pujari_ids


def _expand_booking_impl(
    booking_id: str,
    reason: str,
    *,
    target_pujari_id: str | None = None,
) -> dict:
    """Offer expand wave — does not bump dispatch round (§21.6.E)."""
    r = _redis()
    lock_key = namespaced_key(f"dispatch_lock:{booking_id}")
    lock_token = new_lock_token()
    if not r.set(lock_key, lock_token, nx=True, ex=60):
        log.info("expand_skipped_locked", booking_id=booking_id, reason=reason)
        return {"skipped": "locked"}

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            skip = _skip_if_not_dispatchable(cur, booking_id)
            if skip:
                conn.rollback()
                return skip
            settings = load_dispatch_settings(cur)
            _ensure_dispatch_state(cur, booking_id)
            (
                starts_at,
                deadline,
                scheduled_date,
                scheduled_time,
                booking_class,
                urgency_escalated_at,
            ) = ensure_dispatch_windows(cur, booking_id, settings)
            conn.commit()

            cur.execute("SELECT now()")
            now_db = cur.fetchone()[0]
            if deadline <= now_db:
                return {"skipped": "past_deadline"}
            if starts_at > now_db:
                return {"skipped": "deferred"}

            offer_mode = effective_offer_mode(booking_class, urgency_escalated_at)
            offered_id = _status_id(cur, "assignment", "offered")
            eligibility = launch_eligibility_sql(settings)
            cur.execute(eligibility, (booking_id,))
            candidates = [str(c[0]) for c in cur.fetchall()]
            if target_pujari_id is not None:
                candidates = [c for c in candidates if c == str(target_pujari_id)]
            if not candidates:
                return {"skipped": "no_candidates", "reason": reason}

            if offer_mode == "advance":
                candidates, inbox_capped = filter_candidates_inbox_cap(
                    cur,
                    candidates,
                    settings.max_live_advance_offers_per_pujari,
                )
            else:
                inbox_capped = 0

            live, live_via_duty_on, _redis_live = dispatch_live_candidates(
                cur, r, candidates, settings, offer_mode
            )
            if not live:
                return {"skipped": "no_live_presence", "reason": reason}

            inserted, new_pujari_ids = _insert_live_offers(
                cur,
                booking_id=booking_id,
                offered_id=offered_id,
                live=live,
                booking_class=booking_class,
                urgency_escalated_at=urgency_escalated_at,
                settings=settings,
                scheduled_date=scheduled_date,
                scheduled_time=scheduled_time,
                deadline=deadline,
            )
            conn.commit()
            log.info(
                "urgency_flip_expand_done",
                booking_id=booking_id,
                reason=reason,
                new_offers=inserted,
                live_via_duty_on=live_via_duty_on,
                inbox_capped=inbox_capped,
            )
            if inserted:
                celery_app.send_task(
                    "app.workers.notifications.notify_offers",
                    args=[booking_id],
                    kwargs={"new_pujari_ids": new_pujari_ids},
                )
            return {"reason": reason, "offers": inserted}
    finally:
        conn.close()
        release_lock(r, lock_key, lock_token)


@celery_app.task(name="app.workers.dispatch.expand_booking")
def expand_booking(booking_id: str, reason: str) -> dict:
    return _expand_booking_impl(booking_id, reason)


@celery_app.task(name="app.workers.dispatch.expand_for_pujari")
def expand_for_pujari(pujari_id: str) -> dict:
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT b.id::text
                FROM bookings b
                JOIN booking_dispatch_state bds ON bds.booking_id = b.id
                JOIN status_types st ON st.id = b.status_id
                WHERE st.domain = 'booking' AND st.code = 'requested'
                  AND b.pujari_id IS NULL
                  AND b.cancelled_at IS NULL
                  AND b.paid_at IS NOT NULL
                  AND bds.dispatch_deadline > now()
                  AND (bds.dispatch_starts_at IS NULL OR bds.dispatch_starts_at <= now())
                """
            )
            booking_ids = [r[0] for r in cur.fetchall()]
    finally:
        conn.close()
    touched = 0
    for bid in booking_ids:
        result = _expand_booking_impl(
            bid, "go_online", target_pujari_id=pujari_id
        )
        if result.get("offers", 0) > 0:
            touched += 1
    return {"bookings_scanned": len(booking_ids), "bookings_with_new_offers": touched}
