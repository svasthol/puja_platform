"""
Alembic migrations environment — async psycopg3 + SQLAlchemy 2.0.

CRITICAL: The first three migrations are raw SQL files executed verbatim.
Never let autogenerate produce migrations 001, 002, or 003.
See spec/DATABASE.md "Alembic integration" section.
"""
import asyncio
import os
import sys
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import create_async_engine

config = context.config


def _normalize_psycopg_url(v: str) -> str:
    if v.startswith("postgresql://") or v.startswith("postgresql+psycopg2"):
        v = v.replace("postgresql+psycopg2", "postgresql+psycopg")
        if not v.startswith("postgresql+psycopg"):
            v = v.replace("postgresql://", "postgresql+psycopg://")
    return v


def _migrate_database_url() -> str:
    # Prod cache-1 (Vault): only DATABASE_* — no SECRET_KEY / api.env on orchestrator.
    for key in ("DATABASE_MIGRATE_URL", "DATABASE_ADMIN_URL", "DATABASE_URL"):
        raw = os.environ.get(key)
        if raw and raw.strip():
            return _normalize_psycopg_url(raw.strip())
    from app.core.config import get_settings

    return str(get_settings().DATABASE_URL)


# Do not config.set_main_option("sqlalchemy.url", ...): ConfigParser treats % as
# interpolation (breaks URL-encoded passwords, e.g. Mahadeva%40123). Use env/settings below.
_migrate_url = _migrate_database_url()

if config.config_file_name:
    fileConfig(config.config_file_name)

# Import all models so Alembic sees the metadata
from app.db.base import Base  # noqa: F401, E402
import app.models  # noqa: F401, E402  — imports all models

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(url=_migrate_url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    connectable = create_async_engine(
        _migrate_url,
        poolclass=pool.NullPool,           # Alembic gets a single connection, not a pool
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def do_run_migrations(connection):
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        # Review autogenerate output carefully for excluded objects (see DATABASE.md):
        #   - exclusion constraints (ex_bookings_*)
        #   - partial unique indexes (ux_slot_holds_active, ux_bookings_*)
        #   - triggers and trigger functions
        #   - PostGIS geography columns / gist indexes
        include_schemas=True,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    # psycopg async on Windows requires SelectorEventLoop, not ProactorEventLoop.
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run_migrations_online())
