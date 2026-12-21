"""celery_health.build_workers_health — 10s cache + single inspect under load."""
from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest

from app.services import celery_health


@pytest.mark.asyncio
async def test_build_workers_health_caches_and_single_inspect(monkeypatch):
    celery_health.clear_workers_health_cache()
    inspect_calls = 0

    def _fake_inspect():
        nonlocal inspect_calls
        inspect_calls += 1
        return {"w1@host": [{"name": "sweep"}, {"name": "dispatch"}, {"name": "refund"}, {"name": "reconcile"}, {"name": "notifications"}]}

    monkeypatch.setattr(celery_health, "_inspect_active_queues", _fake_inspect)
    monkeypatch.setattr(celery_health, "_read_sweep_age_seconds", lambda: 5.0)
    monkeypatch.setattr(celery_health, "read_queue_backlog", lambda: {q: 0 for q in celery_health.MONITORED_QUEUES})

    mock_app = MagicMock()
    monkeypatch.setattr("app.workers.celery_app.celery_app", mock_app)

    a, b = await asyncio.gather(
        celery_health.build_workers_health(),
        celery_health.build_workers_health(),
    )
    celery_health.clear_workers_health_cache()

    assert inspect_calls == 1
    assert a["status"] == "ok"
    assert b["status"] == "ok"
    assert a["sweep_age_seconds"] == 5.0


@pytest.mark.asyncio
async def test_build_workers_health_does_not_cache_transient_worker_down(monkeypatch):
    celery_health.clear_workers_health_cache()
    inspect_calls = 0

    def _fake_inspect_empty():
        nonlocal inspect_calls
        inspect_calls += 1
        return {}

    monkeypatch.setattr(celery_health, "_inspect_active_queues", _fake_inspect_empty)
    monkeypatch.setattr(celery_health, "_read_sweep_age_seconds", lambda: 5.0)
    monkeypatch.setattr(celery_health, "read_queue_backlog", lambda: {q: 0 for q in celery_health.MONITORED_QUEUES})

    await celery_health.build_workers_health()
    await celery_health.build_workers_health()
    celery_health.clear_workers_health_cache()

    assert inspect_calls == 2


def test_discover_split_worker_destinations_filters_legacy(monkeypatch):
    class _Insp:
        def ping(self):
            return {
                "celery@app-1": {"ok": "pong"},
                "critical@app-1": {"ok": "pong"},
                "money@app-2": {"ok": "pong"},
                "notify@app-2": {"ok": "pong"},
            }

    monkeypatch.setattr(
        celery_health.celery_app.control,
        "inspect",
        lambda timeout=8.0: _Insp(),
    )
    assert celery_health.discover_split_worker_destinations() == [
        "critical@app-1",
        "money@app-2",
        "notify@app-2",
    ]