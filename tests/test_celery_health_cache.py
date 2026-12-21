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

    def _fake_roles_ok(**_kwargs):
        nonlocal inspect_calls
        inspect_calls += 1
        return {"critical": True, "money": True, "notify": True}

    monkeypatch.setattr(celery_health, "fleet_split_worker_roles", _fake_roles_ok)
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

    def _fake_roles_down(**_kwargs):
        nonlocal inspect_calls
        inspect_calls += 1
        return {"critical": False, "money": False, "notify": False}

    monkeypatch.setattr(celery_health, "fleet_split_worker_roles", _fake_roles_down)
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

        def active_queues(self):
            return {}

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


def test_fleet_split_worker_roles_from_nodenames_when_active_queues_empty(monkeypatch):
    """Prod deploy: ping sees split workers but active_queues(destination=…) was empty (#92)."""

    class _Insp:
        def ping(self):
            return {
                "critical@app-1": {"ok": "pong"},
                "critical@app-2": {"ok": "pong"},
                "money@app-1": {"ok": "pong"},
                "money@app-2": {"ok": "pong"},
                "notify@app-1": {"ok": "pong"},
                "notify@app-2": {"ok": "pong"},
            }

        def active_queues(self):
            return {}

    monkeypatch.setattr(
        celery_health.celery_app.control,
        "inspect",
        lambda timeout=8.0: _Insp(),
    )
    roles = celery_health.fleet_split_worker_roles()
    assert roles == {"critical": True, "money": True, "notify": True}


def test_assess_split_worker_fleet_deploy_two_node_fleet(monkeypatch):
    class _Insp:
        def ping(self):
            return {
                f"{role}@app-{i}": {"ok": "pong"}
                for role in ("critical", "money", "notify")
                for i in (1, 2)
            }

        def active_queues(self):
            return {}

    monkeypatch.setattr(
        celery_health.celery_app.control,
        "inspect",
        lambda timeout=8.0: _Insp(),
    )
    report = celery_health.assess_split_worker_fleet_deploy(min_fleet_workers=6)
    assert report["ready"] is True
    assert len(report["dests"]) == 6


def test_assess_split_worker_fleet_deploy_rejects_legacy(monkeypatch):
    class _Insp:
        def ping(self):
            return {
                "celery@app-1": {"ok": "pong"},
                "critical@app-1": {"ok": "pong"},
                "money@app-1": {"ok": "pong"},
                "notify@app-1": {"ok": "pong"},
            }

        def active_queues(self):
            return {}

    monkeypatch.setattr(
        celery_health.celery_app.control,
        "inspect",
        lambda timeout=8.0: _Insp(),
    )
    report = celery_health.assess_split_worker_fleet_deploy(min_fleet_workers=3)
    assert report["ready"] is False
    assert "legacy_nodenames=" in report["reasons"][0]