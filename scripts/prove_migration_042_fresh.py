"""Bootstrap mg_freshtest from spec/db and apply migration_042 twice (idempotency proof)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

try:
    import psycopg
except ImportError:
    print("psycopg not installed", file=sys.stderr)
    sys.exit(1)

ROOT = Path(__file__).resolve().parents[1]
DB_DIR = ROOT / "spec" / "db"
DB_NAME = "mg_freshtest"


def _admin_url(db: str = "postgres") -> str:
    base = os.environ.get(
        "DATABASE_URL", "postgresql://postgres@127.0.0.1:5433/Mana_Guruji"
    )
    base = base.replace("postgresql+psycopg://", "postgresql://").replace(
        "postgresql+asyncpg://", "postgresql://"
    )
    # swap path db name
    if "/" in base.rsplit("@", 1)[-1]:
        prefix, _ = base.rsplit("/", 1)
        return f"{prefix}/{db}"
    return base


def _run_sql_file(conn: psycopg.Connection, path: Path) -> None:
    sql = path.read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(sql)
    conn.commit()


def main() -> int:
    admin = _admin_url("postgres")
    with psycopg.connect(admin, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (DB_NAME,),
            )
            cur.execute(f"DROP DATABASE IF EXISTS {DB_NAME}")
            cur.execute(f"CREATE DATABASE {DB_NAME}")

    target = _admin_url(DB_NAME)
    with psycopg.connect(target) as conn:
        for name in ("schema.sql", "triggers.sql", "seed.sql"):
            _run_sql_file(conn, DB_DIR / name)
        for path in sorted(DB_DIR.glob("migration_*.sql")):
            if path.name == "migration_042.sql":
                continue
            _run_sql_file(conn, path)

    env = {**os.environ, "DATABASE_URL": target}
    py = sys.executable
    for _ in range(2):
        subprocess.run([py, str(ROOT / "scripts" / "apply_migration_042.py")], check=True, env=env)

    with psycopg.connect(target) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = 'bookings' AND column_name = 'completed_at'"
            )
            assert cur.fetchone() is not None
            cur.execute(
                "SELECT 1 FROM pg_indexes WHERE indexname = 'ix_bookings_pujari_completed_at'"
            )
            assert cur.fetchone() is not None

    print(f"prove_migration_042_fresh: OK ({DB_NAME}, 042 x2)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())