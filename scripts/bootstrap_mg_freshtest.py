"""Drop/recreate mg_freshtest and apply schema, SQL migrations, and apply_migration_* chain."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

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


def _urls() -> tuple[str, str, str]:
    base = os.environ.get(
        "DATABASE_URL", "postgresql://postgres@127.0.0.1:5433/Mana_Guruji"
    )
    base = base.replace("postgresql+psycopg://", "postgresql://").replace(
        "postgresql+asyncpg://", "postgresql://"
    )
    prefix, _ = base.rsplit("/", 1)
    return f"{prefix}/postgres", f"{prefix}/{DB_NAME}", base


def _assert_local_host(url: str) -> None:
    host = (urlparse(url).hostname or "").lower()
    if host not in {"127.0.0.1", "localhost", "::1"}:
        print(
            f"refusing bootstrap: DATABASE_URL host must be localhost or 127.0.0.1, got {host!r}",
            file=sys.stderr,
        )
        raise SystemExit(2)


def main() -> int:
    _, target, base = _urls()
    _assert_local_host(base)
    admin = f"{base.rsplit('/', 1)[0]}/postgres"
    with psycopg.connect(admin, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (DB_NAME,),
            )
            cur.execute(f"DROP DATABASE IF EXISTS {DB_NAME}")
            cur.execute(f"CREATE DATABASE {DB_NAME}")

    with psycopg.connect(target) as conn:
        for name in ("schema.sql", "triggers.sql", "seed.sql"):
            sql = (DB_DIR / name).read_text(encoding="utf-8")
            with conn.cursor() as cur:
                cur.execute(sql)
            conn.commit()
        for path in sorted(DB_DIR.glob("migration_*.sql")):
            sql = path.read_text(encoding="utf-8")
            with conn.cursor() as cur:
                cur.execute(sql)
            conn.commit()

    sync_target = target
    env = {**os.environ, "DATABASE_URL": sync_target}
    sys.path.insert(0, str(ROOT / "scripts"))
    from sql_migrate_manifest import build_sql_migrate_steps  # noqa: E402

    py = sys.executable
    for step in build_sql_migrate_steps():
        subprocess.run([py, str(ROOT / "scripts" / step)], check=True, env=env)

    hostport = target.split("@", 1)[-1]
    print(f"mg_freshtest ready: postgresql://***@{hostport}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())