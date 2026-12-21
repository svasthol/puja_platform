"""Celery worker + queue health for GET /health/workers (not load-balancer)."""
from __future__ import annotations

import asyncio
import time
from copy import deepcopy
from typing import Any

import redis as redis_lib
from anyio import to_thread

from app.core.config import get_settings
from app.workers.celery_app import celery_app
from app.workers.sweep_heartbeat import SWEEP_STALE_SECONDS

MONITORED_QUEUES = ("sweep", "dispatch", "refund", "reconcile", "notifications")
QUEUE_BACKLOG_WARN = 50
WORKERS_HEALTH_CACHE_TTL_S = 10.0

_WORKER_ROLES: dict[str, frozenset[str]] = {
    "critical": frozenset({"sweep", "dispatch"}),
    "money": frozenset({"refund", "reconcile"}),
    "notify": frozenset({"notifications"}),
}
# Prod split systemd units: -n critical@%h | money@%h | notify@%h (PR3 / #83).
_SPLIT_WORKER_NODENAME_PREFIXES = ("critical@", "money@", "notify@")
_INSPECT_TIMEOUT_S = 8.0

_cache_lock = asyncio.Lock()
_cached_monotonic: float = 0.0
_cached_payload: dict[str, Any] | None = None


def clear_workers_health_cache() -> None:
    """Test helper — drop in-process cache."""
    global _cached_monotonic, _cached_payload
    _cached_monotonic = 0.0
    _cached_payload = None


def _broker_redis() -> redis_lib.Redis:
    settings = get_settings()
    return redis_lib.from_url(
        settings.redis_celery_url,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=3,
    )


def read_queue_backlog() -> dict[str, int]:
    """Broker list length per named queue (best-effort)."""
    client = _broker_redis()
    try:
        return {name: int(client.llen(name)) for name in MONITORED_QUEUES}
    finally:
        client.close()


def _worker_roles_from_active_queues(active_queues: dict | None) -> dict[str, bool]:
    roles = {role: False for role in _WORKER_ROLES}
    if not active_queues:
        return roles
    for queues in active_queues.values():
        names = {q.get("name") for q in queues if q.get("name")}
        for role, required in _WORKER_ROLES.items():
            if names & required:
                roles[role] = True
    return roles


def is_split_worker_nodename(nodename: str) -> bool:
    return any(nodename.startswith(p) for p in _SPLIT_WORKER_NODENAME_PREFIXES)


def _roles_from_split_nodenames(nodenames: list[str]) -> dict[str, bool]:
    """Split workers use ``critical@``, ``money@``, ``notify@`` — nodename implies role."""
    roles = {role: False for role in _WORKER_ROLES}
    for nodename in nodenames:
        for role in roles:
            if nodename.startswith(f"{role}@"):
                roles[role] = True
    return roles


def _merge_split_worker_roles(
    dests: list[str], active: dict | None
) -> dict[str, bool]:
    from_queues = _worker_roles_from_active_queues(active)
    from_nodenames = _roles_from_split_nodenames(dests)
    return {role: from_queues[role] or from_nodenames[role] for role in _WORKER_ROLES}


def split_worker_fleet_snapshot(
    *, timeout: float = _INSPECT_TIMEOUT_S
) -> tuple[list[str], dict | None, list[str]]:
    """One inspect round-trip: ping + active_queues, filtered to split nodenames."""
    try:
        insp = celery_app.control.inspect(timeout=timeout)
        if not insp:
            return [], None, []
        ping = insp.ping() or {}
        dests = sorted(n for n in ping if is_split_worker_nodename(n))
        legacy = sorted(n for n in ping if n.startswith("celery@"))
        raw = insp.active_queues() or {}
        filtered = {k: v for k, v in raw.items() if is_split_worker_nodename(k)}
        return dests, filtered if filtered else None, legacy
    except Exception:
        return [], None, []


def discover_split_worker_destinations(*, timeout: float = _INSPECT_TIMEOUT_S) -> list[str]:
    """Nodenames for split workers only — excludes legacy ``celery@<host>`` duplicates."""
    dests, _, _ = split_worker_fleet_snapshot(timeout=timeout)
    return dests


def inspect_split_worker_active_queues(*, timeout: float = _INSPECT_TIMEOUT_S) -> dict | None:
    """active_queues for split workers; filters fleet inspect (no ``destination=`` — unreliable)."""
    _, active, _ = split_worker_fleet_snapshot(timeout=timeout)
    return active


def fleet_split_worker_roles(*, timeout: float = _INSPECT_TIMEOUT_S) -> dict[str, bool]:
    """Union roles across fleet split workers (critical/money/notify anywhere)."""
    dests, active, _ = split_worker_fleet_snapshot(timeout=timeout)
    return _merge_split_worker_roles(dests, active)


def assess_split_worker_fleet_deploy(
    *,
    timeout: float = _INSPECT_TIMEOUT_S,
    min_fleet_workers: int | None = None,
) -> dict[str, Any]:
    """Prod deploy gate: split topology, no legacy ``celery@``, optional 2-node fleet size."""
    dests, active, legacy = split_worker_fleet_snapshot(timeout=timeout)
    roles = _merge_split_worker_roles(dests, active)
    reasons: list[str] = []
    if legacy:
        reasons.append(f"legacy_nodenames={legacy}")
    for role, alive in roles.items():
        if not alive:
            reasons.append(f"role_{role}_missing")
    if min_fleet_workers is not None and len(dests) < min_fleet_workers:
        reasons.append(f"fleet_workers={len(dests)} expected>={min_fleet_workers}")
    return {
        "ready": not reasons,
        "dests": dests,
        "roles": roles,
        "legacy_nodenames": legacy,
        "reasons": reasons,
        "active_queues_seen": bool(active),
    }


def fleet_split_worker_roles_ok(*, timeout: float = _INSPECT_TIMEOUT_S) -> bool:
    dests, active, legacy = split_worker_fleet_snapshot(timeout=timeout)
    if legacy:
        return False
    roles = _merge_split_worker_roles(dests, active)
    return all(roles.values())


def _inspect_active_queues() -> dict | None:
    return inspect_split_worker_active_queues(timeout=_INSPECT_TIMEOUT_S)


def _read_sweep_age_seconds() -> float | None:
    try:
        from app.workers.sweep import get_connection
        from app.workers.sweep_heartbeat import sweep_age_seconds as read_sweep_age_seconds

        sync_conn = get_connection()
        try:
            return read_sweep_age_seconds(sync_conn)
        finally:
            sync_conn.close()
    except Exception:
        return None


async def _compute_workers_health(*, sweep_age_seconds: float | None) -> dict[str, Any]:
    if sweep_age_seconds is None:
        sweep_age_seconds = await to_thread.run_sync(_read_sweep_age_seconds)
    sweep_stale = (
        sweep_age_seconds is None or sweep_age_seconds > SWEEP_STALE_SECONDS
    )
    role_alive = await to_thread.run_sync(
        lambda: fleet_split_worker_roles(timeout=_INSPECT_TIMEOUT_S)
    )
    backlog = await to_thread.run_sync(read_queue_backlog)

    workers = {
        "beat": {
            "alive": not sweep_stale,
            "inferred_from": "sweep_heartbeat",
        },
        "critical": {"alive": role_alive["critical"], "queues": sorted(_WORKER_ROLES["critical"])},
        "money": {"alive": role_alive["money"], "queues": sorted(_WORKER_ROLES["money"])},
        "notify": {"alive": role_alive["notify"], "queues": sorted(_WORKER_ROLES["notify"])},
    }

    degraded_reasons: list[str] = []
    if sweep_stale:
        degraded_reasons.append("sweep_stale")
    for role in ("critical", "money", "notify"):
        if not workers[role]["alive"]:
            degraded_reasons.append(f"worker_{role}_down")

    degraded = bool(degraded_reasons)
    status = "degraded" if degraded else "ok"

    return {
        "status": status,
        "degraded": degraded,
        "degraded_reasons": degraded_reasons,
        "sweep_age_seconds": sweep_age_seconds,
        "sweep_stale": sweep_stale,
        "queue_backlog": backlog,
        "queue_backlog_warn_threshold": QUEUE_BACKLOG_WARN,
        "workers": workers,
        "env": get_settings().APP_ENV,
    }


async def build_workers_health(
    *,
    sweep_age_seconds: float | None = None,
) -> dict[str, Any]:
    """Compose monitoring payload; shared 10s cache, one inspect at a time."""
    global _cached_monotonic, _cached_payload
    now = time.monotonic()
    async with _cache_lock:
        if (
            _cached_payload is not None
            and (now - _cached_monotonic) < WORKERS_HEALTH_CACHE_TTL_S
        ):
            return deepcopy(_cached_payload)
        payload = await _compute_workers_health(sweep_age_seconds=sweep_age_seconds)
        # Do not cache worker-registration lag (common ~30–90s after systemctl restart).
        transient_worker = any(
            str(r).startswith("worker_") for r in payload.get("degraded_reasons", [])
        )
        if not transient_worker:
            _cached_payload = payload
            _cached_monotonic = now
        return deepcopy(payload)