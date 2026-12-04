"""Create Mana_Guruji + postgis/pgcrypto/btree_gist if missing (DATABASE_SUPERUSER_URL — prod fleet only)."""

from __future__ import annotations

import os
import sys

try:
    import psycopg
except ImportError:
    print("psycopg not installed — activate prod venv", file=sys.stderr)
    sys.exit(1)

DB_NAME = os.environ.get("PROD_DB_NAME", "Mana_Guruji")


def _sync_url(database: str) -> str:
    url = os.environ["DATABASE_SUPERUSER_URL"]
    url = url.replace("postgresql+psycopg://", "postgresql://").replace(
        "postgresql+asyncpg://", "postgresql://"
    )
    if database == "postgres":
        # Force catalog DB for CREATE DATABASE
        from urllib.parse import urlparse, urlunparse

        p = urlparse(url)
        return urlunparse(p._replace(path="/postgres"))
    from urllib.parse import urlparse, urlunparse

    p = urlparse(url)
    return urlunparse(p._replace(path=f"/{database}"))


def _validate_superuser_host() -> None:
    from urllib.parse import urlparse

    url = os.environ.get("DATABASE_SUPERUSER_URL", "")
    p = urlparse(
        url.replace("postgresql+psycopg://", "postgresql://").replace(
            "postgresql+asyncpg://", "postgresql://"
        )
    )
    host = (p.hostname or "").lower()
    if host in ("postgres", "db", "localhost", "127.0.0.1"):
        raise SystemExit(
            f"prod_ensure_database: DATABASE_SUPERUSER_URL host={host!r} — "
            "use HAProxy 10.50.1.167:5000 (not Docker hostname 'postgres'). "
            "Update Vault prod-orchestrator-env."
        )
    if p.port != 5000:
        raise SystemExit(
            f"prod_ensure_database: DATABASE_SUPERUSER_URL port={p.port!r} — use :5000 (HAProxy)."
        )


def main() -> None:
    _validate_superuser_host()
    with psycopg.connect(_sync_url("postgres"), autocommit=True) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (DB_NAME,)
        ).fetchone()
        if not exists:
            conn.execute(f'CREATE DATABASE "{DB_NAME}"')
            print(f"prod_ensure_database: created {DB_NAME}")
        else:
            print(f"prod_ensure_database: {DB_NAME} already exists")

    with psycopg.connect(_sync_url(DB_NAME), autocommit=True) as conn:
        for ext in ("postgis", "pgcrypto", "btree_gist"):
            conn.execute(f'CREATE EXTENSION IF NOT EXISTS "{ext}"')
            print(f"prod_ensure_database: extension {ext} OK")


if __name__ == "__main__":
    main()