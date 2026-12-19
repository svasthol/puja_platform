"""
Pytest fixtures for launch-gate tests.

Requires a live PostgreSQL 16 + PostGIS built from spec/db/*.sql and reachable
via DATABASE_URL. These are integration tests by design: the whole point of this
platform is that the DATABASE enforces the invariants, so tests that mock the DB
would prove nothing. Run:

    createdb Mana_Guruji
    psql -d Mana_Guruji -f spec/db/schema.sql -f spec/db/triggers.sql \
         -f spec/db/seed.sql -f spec/db/migration_002.sql -f spec/db/migration_003.sql \
         -f spec/db/migration_004.sql -f spec/db/migration_005.sql -f spec/db/migration_006.sql \
         -f spec/db/migration_009.sql -f spec/db/migration_010.sql -f spec/db/migration_011.sql \
         -f spec/db/migration_012.sql -f spec/db/migration_013.sql -f spec/db/migration_014.sql \
         -f spec/db/migration_015.sql -f spec/db/migration_016.sql -f spec/db/migration_017.sql \
         -f spec/db/migration_018.sql -f spec/db/migration_019.sql -f spec/db/migration_020.sql \
         -f spec/db/migration_021.sql -f spec/db/migration_022.sql -f spec/db/migration_023.sql \
         -f spec/db/migration_024.sql -f spec/db/migration_025.sql \
         -f spec/db/migration_026.sql -f spec/db/migration_027.sql \
         -f spec/db/migration_028.sql -f spec/db/migration_029.sql -f spec/db/migration_030.sql \
         -f spec/db/migration_031.sql -f spec/db/migration_032.sql -f spec/db/migration_033.sql \
         -f spec/db/migration_034.sql -f spec/db/migration_035.sql -f spec/db/migration_036.sql \
         -f spec/db/migration_037.sql
    export DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:5433/Mana_Guruji
    pytest -q
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import uuid
from pathlib import Path

import pytest
import pytest_asyncio
from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# Load project .env so pytest uses the same DATABASE_URL as local dev.
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

# psycopg async cannot run on Windows ProactorEventLoop (pytest-asyncio default).
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://postgres@127.0.0.1:5433/Mana_Guruji"
)

_TDS_V3_MIGRATIONS = ("028", "029", "030", "031", "032", "033", "034", "035", "036", "037")


@pytest.fixture(scope="session", autouse=True)
def ensure_tds_v3_migration_chain(engine):
    """Apply idempotent TDS v3 SQL chain so dev DBs match 028→033 before tests run."""

    async def _apply() -> None:
        mig_dir = Path(__file__).resolve().parents[1] / "spec" / "db"
        triggers_path = mig_dir / "triggers.sql"
        trigger_sql = None
        if triggers_path.is_file():
            text_body = triggers_path.read_text(encoding="utf-8")
            match = re.search(
                r"(CREATE OR REPLACE FUNCTION trg_set_booking_pujari_on_accept\(\).*?\$\$ LANGUAGE plpgsql;)",
                text_body,
                re.DOTALL,
            )
            if match:
                trigger_sql = match.group(1)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async def _refunds_check_includes_duplicate_payment(session) -> bool:
            row = (
                await session.execute(
                    text(
                        """
                        SELECT 1 FROM pg_constraint c
                        JOIN pg_class t ON t.oid = c.conrelid
                        WHERE t.relname = 'refunds'
                          AND c.conname = 'refunds_reason_check'
                          AND pg_get_constraintdef(c.oid) LIKE '%duplicate_payment%'
                        """
                    )
                )
            ).scalar_one_or_none()
            return row is not None

        async def _payments_check_includes_duplicate_capture(session) -> bool:
            row = (
                await session.execute(
                    text(
                        """
                        SELECT 1 FROM pg_constraint c
                        JOIN pg_class t ON t.oid = c.conrelid
                        WHERE t.relname = 'payments'
                          AND c.conname = 'payments_status_check'
                          AND pg_get_constraintdef(c.oid) LIKE '%duplicate_capture%'
                        """
                    )
                )
            ).scalar_one_or_none()
            return row is not None

        async with maker() as session:
            async with session.begin():
                for number in _TDS_V3_MIGRATIONS:
                    if number == "034" and await _refunds_check_includes_duplicate_payment(
                        session
                    ):
                        continue
                    if number == "037" and await _payments_check_includes_duplicate_capture(
                        session
                    ):
                        continue
                    path = mig_dir / f"migration_{number}.sql"
                    if path.is_file():
                        await session.execute(text(path.read_text(encoding="utf-8")))
                if trigger_sql and "035" in _TDS_V3_MIGRATIONS:
                    await session.execute(text(trigger_sql))

    asyncio.run(_apply())
    yield


@pytest.fixture(scope="session")
def engine():
    eng = create_async_engine(DATABASE_URL, echo=False)
    yield eng


@pytest_asyncio.fixture
async def session(engine):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        yield s


@pytest_asyncio.fixture(autouse=True)
async def _db_session_timezone_utc(session, request):
    if request.node.get_closest_marker("repo_gate_only"):
        return
    await session.execute(text("SET TIME ZONE 'UTC'"))
    await session.commit()


@pytest_asyncio.fixture
async def seed(engine):
    """Idempotent baseline fixtures: 2 customers, 2 pujaris, 1 puja, 1 address, policy."""
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        async with s.begin():
            await s.execute(text("""
                INSERT INTO cancellation_policies (name, refund_pct_before_24h, refund_pct_after_24h)
                VALUES ('standard', 100, 50) ON CONFLICT (name) DO NOTHING;
            """))
            await s.execute(text("""
                INSERT INTO puja_categories (name) VALUES ('Test Cat') ON CONFLICT (name) DO NOTHING;
            """))
            await s.execute(text("""
                INSERT INTO pujas (id, category_id, name, default_price, duration_minutes, is_active)
                VALUES ('11111111-1111-1111-1111-111111111111',
                        (SELECT id FROM puja_categories WHERE name='Test Cat'),
                        'Test Puja', 2100.00, 90, true)
                ON CONFLICT (id) DO NOTHING;
            """))
            for u, ph in [
                ('aaaaaaaa-0000-0000-0000-000000000001', '+910000000001'),
                ('aaaaaaaa-0000-0000-0000-000000000002', '+910000000002'),
                ('bbbbbbbb-0000-0000-0000-000000000001', '+910000000011'),
                ('bbbbbbbb-0000-0000-0000-000000000002', '+910000000012'),
            ]:
                await s.execute(text(
                    "INSERT INTO users (id, full_name, phone) VALUES (:id,'T',:ph) "
                    "ON CONFLICT (id) DO NOTHING"), {"id": u, "ph": ph})
            for pj, u in [
                ('cccccccc-0000-0000-0000-000000000001', 'bbbbbbbb-0000-0000-0000-000000000001'),
                ('cccccccc-0000-0000-0000-000000000002', 'bbbbbbbb-0000-0000-0000-000000000002'),
            ]:
                await s.execute(text(
                    "INSERT INTO pujaris (id, user_id, verification_status) "
                    "VALUES (:pj,:u,'verified') ON CONFLICT (user_id) DO NOTHING"), {"pj": pj, "u": u})
            await s.execute(text("""
                INSERT INTO service_areas (city, zone_name, is_active)
                VALUES ('Hyderabad', 'Test Zone', true)
                ON CONFLICT (city, zone_name) DO NOTHING;
            """))
            await s.execute(text("""
                INSERT INTO addresses (id, user_id, line1, city, latitude, longitude,
                    service_area_id, geom)
                VALUES ('dddddddd-0000-0000-0000-000000000001',
                        'aaaaaaaa-0000-0000-0000-000000000001','L1','Hyd',17.4,78.4,
                        (SELECT id FROM service_areas WHERE city='Hyderabad' AND zone_name='Test Zone'),
                        ST_SetSRID(ST_MakePoint(78.4,17.4),4326)::geography)
                ON CONFLICT (id) DO NOTHING;
            """))
    return True


@pytest.fixture(autouse=True)
def _enable_legacy_payment_modes_in_tests(request, monkeypatch):
    """Legacy integration tests predate booking_fee launch; Sprint 1 tests opt out."""
    if request.node.get_closest_marker("booking_fee_launch"):
        return
    if request.node.get_closest_marker("repo_gate_only"):
        return
    from app.core.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "FULL_ONLINE_ENABLED", True)
    monkeypatch.setattr("app.services.booking_service._settings", settings)


@pytest.fixture(scope="session", autouse=True)
def _load_launch_service_boundary():
    from app.core.config import get_settings
    from app.services.service_boundary import init_boundary, resolve_geojson_path

    settings = get_settings()
    path = resolve_geojson_path(settings.SERVICE_BOUNDARY_GEOJSON_PATH)
    init_boundary(path)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "booking_fee_launch: Sprint 1 tests with FULL_ONLINE_ENABLED=false",
    )
    config.addinivalue_line(
        "markers",
        "repo_gate_only: skip app/db autouse fixtures (deploy preflight / manifest)",
    )


@pytest.fixture
def uniq():
    """Fresh, collision-free values per test so the suite is rerunnable without teardown."""
    import datetime as _dt
    import random as _r

    class U:
        def __init__(self):
            # a random future date keeps (pujari, slot_date, slot_time) unique across runs
            self.date = (_dt.date(2035, 1, 1) + _dt.timedelta(days=_r.randint(0, 3000))).isoformat()
            self.date2 = (_dt.date(2045, 1, 1) + _dt.timedelta(days=_r.randint(0, 3000))).isoformat()

        @staticmethod
        def id():
            return str(uuid.uuid4())

    return U()


@pytest_asyncio.fixture(autouse=True)
async def restore_platform_settings(engine):
    """Snapshot platform_settings and restore after every test so a suite run
    never leaves admin config mutated — keeps the dev DB and mg_freshtest
    rerunnable without per-module pytestmark."""
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as s:
        before = {
            k: v
            for k, v in (
                await s.execute(text("SELECT key, value_json FROM platform_settings"))
            ).all()
        }
    yield
    async with maker() as s:
        async with s.begin():
            after = {
                k: v
                for k, v in (
                    await s.execute(text("SELECT key, value_json FROM platform_settings"))
                ).all()
            }
            for key, val in after.items():
                if key not in before:
                    await s.execute(
                        text("DELETE FROM platform_settings WHERE key = :k"), {"k": key}
                    )
                elif val != before[key]:
                    await s.execute(
                        text(
                            "UPDATE platform_settings SET value_json = CAST(:v AS jsonb), "
                            "updated_at = now() WHERE key = :k"
                        ),
                        {"k": key, "v": json.dumps(before[key])},
                    )
            for key, val in before.items():
                if key not in after:
                    await s.execute(
                        text(
                            "INSERT INTO platform_settings (key, value_json) "
                            "VALUES (:k, CAST(:v AS jsonb))"
                        ),
                        {"k": key, "v": json.dumps(val)},
                    )
