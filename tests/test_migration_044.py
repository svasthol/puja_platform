"""Migration 044 — partner duty_on columns + advance duty settings."""
from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

_MIGRATION_SQL = (Path(__file__).resolve().parents[1] / "spec/db/migration_044.sql").read_text(
    encoding="utf-8"
)


@pytest.mark.asyncio
async def test_migration_044_idempotent(session):
    await session.execute(
        text(
            "DELETE FROM platform_settings WHERE key IN "
            "('advance_duty_stale_hours', 'advance_duty_union_enabled')"
        )
    )
    await session.execute(text(_MIGRATION_SQL))
    await session.commit()
    await session.execute(text(_MIGRATION_SQL))
    await session.commit()

    union = (
        await session.execute(
            text(
                "SELECT value_json FROM platform_settings WHERE key = 'advance_duty_union_enabled'"
            )
        )
    ).scalar_one()
    stale = (
        await session.execute(
            text(
                "SELECT value_json FROM platform_settings WHERE key = 'advance_duty_stale_hours'"
            )
        )
    ).scalar_one()
    assert union is False
    assert stale == 6