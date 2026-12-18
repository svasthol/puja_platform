"""LB /health vs ops /health/workers (token-gated)."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.main import create_app

_TEST_TOKEN = "test-health-workers-token-32chars-min"


@pytest.fixture
def api_app(monkeypatch):
    monkeypatch.setenv("HEALTH_WORKERS_TOKEN", _TEST_TOKEN)
    get_settings.cache_clear()
    app = create_app()
    yield app
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_health_ok_when_db_and_redis_up(api_app):
    """Uses real db/redis from test env (mg_freshtest); skips if redis down."""
    from app.core.redis_client import RedisUnavailable

    try:
        from app.core.redis_client import redis_ping

        if not await redis_ping():
            pytest.skip("redis unavailable")
    except RedisUnavailable:
        pytest.skip("redis unavailable")

    transport = ASGITransport(app=api_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/health")

    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["db"] is True
    assert body["redis"] is True
    assert "sweep_age_seconds" not in body


@pytest.mark.asyncio
async def test_health_workers_disabled_without_token_config(monkeypatch):
    monkeypatch.delenv("HEALTH_WORKERS_TOKEN", raising=False)
    monkeypatch.setenv("HEALTH_WORKERS_TOKEN", "")
    get_settings.cache_clear()
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/health/workers", headers={"X-Health-Token": _TEST_TOKEN})
    get_settings.cache_clear()
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_health_workers_wrong_token_returns_404(api_app):
    transport = ASGITransport(app=api_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/health/workers", headers={"X-Health-Token": "wrong"})
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_health_workers_missing_header_returns_404(api_app):
    transport = ASGITransport(app=api_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/health/workers")
    assert res.status_code == 404


@pytest.mark.asyncio
async def test_health_workers_degraded_when_sweep_stale(api_app):
    payload = {
        "status": "degraded",
        "degraded": True,
        "degraded_reasons": ["sweep_stale"],
        "sweep_age_seconds": 999.0,
        "sweep_stale": True,
        "queue_backlog": {"sweep": 0},
        "workers": {"beat": {"alive": False}},
    }
    headers = {"X-Health-Token": _TEST_TOKEN}
    with patch(
        "app.services.celery_health.build_workers_health",
        new_callable=AsyncMock,
        return_value=payload,
    ):
        transport = ASGITransport(app=api_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/health/workers", headers=headers)

    assert res.status_code == 503
    assert res.json()["sweep_stale"] is True


@pytest.mark.asyncio
async def test_health_workers_ok_when_workers_healthy(api_app):
    payload = {
        "status": "ok",
        "degraded": False,
        "degraded_reasons": [],
        "sweep_age_seconds": 10.0,
        "sweep_stale": False,
        "queue_backlog": {},
        "workers": {"notify": {"alive": True}},
    }
    headers = {"X-Health-Token": _TEST_TOKEN}
    with patch(
        "app.services.celery_health.build_workers_health",
        new_callable=AsyncMock,
        return_value=payload,
    ):
        transport = ASGITransport(app=api_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/health/workers", headers=headers)

    assert res.status_code == 200
    assert res.json()["status"] == "ok"