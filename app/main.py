"""
FastAPI application factory.

Start locally:
    uvicorn app.main:app --reload --port 8000
"""
import hmac
from contextlib import asynccontextmanager

import structlog
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import ORJSONResponse
from sqlalchemy import text

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.exceptions import EXCEPTION_HANDLERS
from app.core.logging import RequestIDMiddleware, configure_logging
from app.core.redis_client import (
    RedisUnavailable,
    close_redis,
    init_redis,
    redis_ping,
)
from app.db.engine import engine
from app.monitoring.middleware import MonitoringMiddleware
from app.monitoring.metrics import get_metrics_content_type, render_metrics
from app.monitoring.sentry_bridge import init_sentry
from app.services.service_boundary import init_boundary, resolve_geojson_path

settings = get_settings()
configure_logging(debug=settings.DEBUG)
log = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("startup", env=settings.APP_ENV)
    init_sentry(settings.SENTRY_DSN, environment=settings.APP_ENV)
    await init_redis()
    app.state.redis_ready = True
    boundary_path = resolve_geojson_path(settings.SERVICE_BOUNDARY_GEOJSON_PATH)
    try:
        init_boundary(boundary_path)
    except (OSError, ValueError, FileNotFoundError) as exc:
        log.error("service_boundary_startup_failed", error=str(exc), path=str(boundary_path))
        raise
    yield
    await engine.dispose()
    await close_redis()
    log.info("shutdown")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.APP_NAME,
        default_response_class=ORJSONResponse,
        docs_url="/docs" if settings.DEBUG else None,
        redoc_url="/redoc" if settings.DEBUG else None,
        openapi_url="/openapi.json" if settings.DEBUG else None,
        lifespan=lifespan,
        exception_handlers=EXCEPTION_HANDLERS,  # type: ignore[arg-type]
    )

    app.add_middleware(RequestIDMiddleware)
    if settings.METRICS_ENABLED:
        app.add_middleware(MonitoringMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    @app.get("/health/live")
    async def health_live():
        """Liveness only — no DB/Redis (use for device LAN reachability probes)."""
        return {"status": "ok"}

    @app.get("/health")
    async def health():
        """Load-balancer readiness: PostgreSQL + Redis only (not Celery/sweep)."""
        db_ok = redis_ok = False
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            db_ok = True
        except Exception as exc:  # noqa: BLE001
            log.error("health_db_fail", error=str(exc))
        try:
            redis_ok = await redis_ping()
        except Exception as exc:  # noqa: BLE001
            log.error("health_redis_fail", error=str(exc))
        status = "ok" if (db_ok and redis_ok) else "degraded"
        return ORJSONResponse(
            status_code=200 if status == "ok" else 503,
            content={
                "status": status,
                "db": db_ok,
                "redis": redis_ok,
                "env": settings.APP_ENV,
            },
        )

    def _require_health_workers_token(
        x_health_token: str | None = Header(default=None, alias="X-Health-Token"),
    ) -> None:
        expected = (get_settings().HEALTH_WORKERS_TOKEN or "").strip()
        if not expected:
            raise HTTPException(status_code=404)
        provided = (x_health_token or "").strip()
        if not provided or not hmac.compare_digest(provided, expected):
            raise HTTPException(status_code=404)

    @app.get("/health/workers")
    async def health_workers(
        _: None = Depends(_require_health_workers_token),
    ):
        """Ops/monitoring: sweep heartbeat, queue backlog, Celery worker roles. Not for LB."""
        from app.services.celery_health import build_workers_health

        payload = await build_workers_health()
        status_code = 503 if payload.get("degraded") else 200
        return ORJSONResponse(status_code=status_code, content=payload)

    if settings.METRICS_ENABLED:

        @app.get("/metrics")
        async def metrics():
            """Prometheus / OpenMetrics scrape endpoint."""
            from starlette.responses import Response

            return Response(content=render_metrics(), media_type=get_metrics_content_type())

    return app


app = create_app()
