"""Migration 043 — idempotent launch dispatch defaults."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import text

_MIGRATION_SQL = (Path(__file__).resolve().parents[1] / "spec/db/migration_043.sql").read_text(
    encoding="utf-8"
)


@pytest.mark.asyncio
async def test_migration_043_idempotent_and_preserves_admin_edit(session):
  await session.execute(text(_MIGRATION_SQL))
  await session.commit()

  async def _val(key: str):
    row = (
      await session.execute(
        text("SELECT value_json FROM platform_settings WHERE key = :k"),
        {"k": key},
      )
    ).scalar_one()
    return row

  assert await _val("min_booking_lead_hours") == 12
  assert await _val("reconfirm_ping_hours_before_slot") == 8

  await session.execute(
    text(
      """
      UPDATE platform_settings SET value_json = '99'::jsonb
      WHERE key = 'urgency_escalation_lead_hours'
      """
    )
  )
  await session.commit()
  await session.execute(text(_MIGRATION_SQL))
  await session.commit()
  assert await _val("urgency_escalation_lead_hours") == 99

  await session.execute(text(_MIGRATION_SQL))
  await session.commit()
  min_row = await _val("min_booking_lead_hours")
  assert min_row == 12