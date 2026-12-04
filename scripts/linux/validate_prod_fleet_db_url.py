#!/usr/bin/env python3
"""Fail fast when orchestrator DB URLs look like dev/Docker, not prod HAProxy :5000."""

from __future__ import annotations

import os
import sys
from urllib.parse import urlparse

DEV_HOSTS = frozenset({"postgres", "db", "database", "localhost", "127.0.0.1"})
HAPROXY_PORT = 5000


def _check(name: str, url: str | None, *, require_port_5000: bool) -> None:
    if not url:
        return
    u = url.replace("postgresql+psycopg://", "postgresql://").replace(
        "postgresql+asyncpg://", "postgresql://"
    )
    p = urlparse(u)
    host = (p.hostname or "").lower()
    port = p.port

    if host in DEV_HOSTS:
        raise SystemExit(
            f"validate_prod_fleet_db_url: {name} host={host!r} is dev/Docker — "
            f"prod must use app HAProxy IP (e.g. 10.50.1.167) port {HAPROXY_PORT}, not hostname 'postgres'.\n"
            f"Fix: OCI Vault prod-orchestrator-env → new version (see PROD_VAULT_DEPLOY_OPS_LAYMAN.md)."
        )

    if require_port_5000 and port != HAPROXY_PORT:
        raise SystemExit(
            f"validate_prod_fleet_db_url: {name} port={port!r} — orchestrator URLs must use "
            f"HAProxy :{HAPROXY_PORT} on app-1 (not PgBouncer :6432)."
        )


def main() -> int:
    component = os.environ.get("DEPLOY_COMPONENT", "")
    if component == "db_provision_only":
        _check(
            "DATABASE_SUPERUSER_URL",
            os.environ.get("DATABASE_SUPERUSER_URL"),
            require_port_5000=True,
        )
    elif component in ("db_bootstrap_only", "db_migrate_only", "full"):
        for key in (
            "DATABASE_ADMIN_URL",
            "DATABASE_MIGRATE_URL",
            "DATABASE_SUPERUSER_URL",
        ):
            _check(key, os.environ.get(key), require_port_5000=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())