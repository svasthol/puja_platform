"""Partner header aggregates — realized INR at completion + display rating."""
from __future__ import annotations

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings

_EARNED_EXPR = """
(
  CASE WHEN b.payment_mode = 'booking_fee' THEN 0
       ELSE COALESCE(b.amount_due_online, 0) END
  + CASE WHEN b.balance_collected_at IS NOT NULL
         THEN COALESCE(b.balance_collected_amount, 0) ELSE 0 END
)
"""


def partner_dashboard_aggregate_sql() -> str:
    """SQL for today/week aggregates (EXPLAIN + runtime must stay identical)."""
    return f"""
                WITH bounds AS (
                    SELECT
                        (date_trunc('day', now() AT TIME ZONE :tz) AT TIME ZONE :tz)
                            AS today_start,
                        (date_trunc('week', now() AT TIME ZONE :tz) AT TIME ZONE :tz)
                            AS week_start
                ),
                jobs AS (
                    SELECT
                        b.completed_at,
                        {_EARNED_EXPR} AS earned_inr,
                        (
                            b.payment_mode <> 'booking_fee'
                            AND COALESCE(b.amount_due_online, 0) > 0
                        ) AS settlement_flag
                    FROM bookings b
                    CROSS JOIN bounds
                    WHERE b.pujari_id = :pid
                      AND b.cancelled_at IS NULL
                      AND b.completed_at IS NOT NULL
                      AND b.completed_at >= bounds.week_start
                )
                SELECT
                    COALESCE(SUM(j.earned_inr) FILTER (
                        WHERE j.completed_at >= (SELECT today_start FROM bounds)
                    ), 0) AS today_inr,
                    COALESCE(SUM(j.earned_inr) FILTER (
                        WHERE j.completed_at >= (SELECT week_start FROM bounds)
                    ), 0) AS week_inr,
                    COUNT(*) FILTER (
                        WHERE j.completed_at >= (SELECT today_start FROM bounds)
                    )::int AS today_jobs,
                    COUNT(*) FILTER (
                        WHERE j.completed_at >= (SELECT week_start FROM bounds)
                    )::int AS week_jobs,
                    BOOL_OR(j.settlement_flag) FILTER (
                        WHERE j.completed_at >= (SELECT week_start FROM bounds)
                    ) AS settlement_any
                FROM jobs j
                """


async def partner_dashboard_summary(
    db: AsyncSession, *, pujari_id: uuid.UUID
) -> dict:
    settings = get_settings()
    tz = settings.PLATFORM_TIMEZONE
    now_utc = dt.datetime.now(dt.UTC)

    agg = (
        await db.execute(
            text(partner_dashboard_aggregate_sql()),
            {"pid": str(pujari_id), "tz": tz},
        )
    ).mappings().one()

    rating_row = (
        await db.execute(
            text(
                """
                SELECT
                    COUNT(*)::int AS rating_count,
                    CASE WHEN COUNT(*) > 0 THEN
                        to_char(ROUND(AVG(rating)::numeric, 1), 'FM9.0')
                    END AS rating
                FROM reviews
                WHERE pujari_id = :pid
                """
            ),
            {"pid": str(pujari_id)},
        )
    ).mappings().one()

    def _money(v: object) -> str:
        return format(Decimal(str(v)).quantize(Decimal("0.01")), "f")

    settlement_note = None
    if agg["settlement_any"]:
        settlement_note = "Online portion subject to settlement."

    return {
        "today_inr": _money(agg["today_inr"]),
        "week_inr": _money(agg["week_inr"]),
        "today_jobs": int(agg["today_jobs"] or 0),
        "week_jobs": int(agg["week_jobs"] or 0),
        "rating": rating_row["rating"],
        "rating_count": int(rating_row["rating_count"] or 0),
        "currency": "INR",
        "timezone": tz,
        "as_of": now_utc,
        "settlement_note": settlement_note,
    }