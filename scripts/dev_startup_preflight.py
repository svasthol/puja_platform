#!/usr/bin/env python3
"""Pre-uvicorn checks: venv imports, Redis reachability, dev env conventions.

Exit 0 = ready; 1 = fix reported issues before starting uvicorn.
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import socket
import sys
from pathlib import Path
from urllib.parse import urlparse

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def _check_imports() -> list[str]:
    errors: list[str] = []
    for mod in ("annotated_doc", "fastapi", "redis"):
        if importlib.util.find_spec(mod) is None:
            errors.append(
                f"Missing Python package {mod!r}. Run: uv pip install -r requirements.txt"
            )
    return errors


def _redis_probe(host: str, port: int, timeout: float = 5.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, "tcp_ok"
    except OSError as exc:
        return False, type(exc).__name__


async def _redis_ping(url: str) -> tuple[bool, str]:
    try:
        import redis.asyncio as aioredis

        client = aioredis.from_url(url, socket_connect_timeout=5)
        try:
            await client.ping()
            return True, "ping_ok"
        finally:
            await client.aclose()
    except Exception as exc:
        return False, f"{type(exc).__name__}:{exc}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Dev startup preflight for Puja API")
    parser.add_argument("--no-redis", action="store_true", help="Skip Redis TCP/PING checks")
    args = parser.parse_args()

    import_errors = _check_imports()
    if import_errors:
        for msg in import_errors:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 1

    from dotenv import load_dotenv

    from app.core.config import get_settings

    load_dotenv(_REPO_ROOT / ".env", override=True, encoding="utf-8")
    get_settings.cache_clear()
    settings = get_settings()

    cache_url = settings.redis_cache_url
    parsed = urlparse(cache_url)
    host = parsed.hostname or "localhost"
    port = parsed.port or 6379
    is_loopback = host in ("127.0.0.1", "localhost", "::1")

    errors: list[str] = []
    warnings: list[str] = []

    if settings.APP_ENV == "development" and not is_loopback:
        warnings.append(
            f"APP_ENV=development but Redis host is {host!r} (not localhost). "
            "Local API needs reachable Redis — use redis://127.0.0.1:6379/0 in .env "
            "or an SSH tunnel (scripts/staging_db_tunnel.py pattern)."
        )

    if not args.no_redis:
        tcp_ok, tcp_detail = _redis_probe(host, port)
        if not tcp_ok:
            errors.append(
                f"Redis unreachable at {host}:{port} ({tcp_detail}). "
                "Start local Redis (Docker: docker run -d -p 6379:6379 redis:7-alpine) "
                "or fix REDIS_URL / REDIS_DB_CACHE in .env."
            )
        else:
            if sys.platform == "win32":
                asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
            ping_ok, ping_detail = asyncio.run(_redis_ping(cache_url))
            if not ping_ok:
                errors.append(f"Redis PING failed ({ping_detail}) for cache URL.")

    for msg in warnings:
        print(f"WARN: {msg}")
    for msg in errors:
        print(f"ERROR: {msg}", file=sys.stderr)

    if errors:
        print("\ndev_startup_preflight: FAIL — resolve errors above, then retry.", file=sys.stderr)
        return 1

    print("dev_startup_preflight: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())