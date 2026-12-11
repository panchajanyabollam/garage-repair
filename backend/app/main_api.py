"""FastAPI app factory: core API (/v1) + channel endpoints (Retell, SMS, email, chat, leads).

Run locally: `uv run uvicorn app.main_api:create_app --factory --reload`.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app import __version__
from app.channels.voice.retell import router as retell_router
from app.core.api.errors import install_error_handlers
from app.core.api.v1 import agent as agent_api
from app.core.api.v1 import crm as crm_api
from app.core.api.v1 import dashboard as dashboard_api
from app.core.api.v1 import jobs as jobs_api
from app.core.api.v1 import me as me_api
from app.core.api.v1 import onboarding as onboarding_api
from app.core.api.v1 import people as people_api
from app.core.api.v1 import settings as settings_api
from app.core.api.v1 import tech as tech_api
from app.core.api.v1 import tenants as tenants_api
from app.core.auth.clerk import ClerkVerifier
from app.core.auth.resolvers import default_resolvers
from app.core.auth.tenant_context import TenantResolver, tenant_context_middleware
from app.core.config.effective import ConfigCache, RedisConfigCache
from app.core.services.holds import HoldStore, RedisHoldStore
from app.observability.health import HealthCheck, default_checks, run_checks
from app.observability.logging import bind_context, clear_context, configure_logging, get_logger
from app.observability.sentry import init_sentry
from app.settings import Settings, get_settings

log = get_logger(__name__)


def create_app(
    settings: Settings | None = None,
    health_checks: dict[str, HealthCheck] | None = None,
    tenant_resolvers: list[TenantResolver] | None = None,
    config_cache: ConfigCache | None = None,
    hold_store: HoldStore | None = None,
    clock: Callable[[], datetime] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.LOG_LEVEL, json=settings.LOG_JSON)
    init_sentry(settings, component="api")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        log.info("api.startup", env=settings.ENV.value, version=__version__, use_fakes=settings.USE_FAKES)
        yield
        log.info("api.shutdown")

    app = FastAPI(
        title=f"{settings.PRODUCT_NAME} API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/docs" if not settings.is_deployed else None,
        openapi_url="/v1/openapi.json",
    )
    app.state.settings = settings
    app.state.health_checks = health_checks if health_checks is not None else default_checks(settings)
    app.state.config_cache = (
        config_cache if config_cache is not None else RedisConfigCache(settings.REDIS_URL)
    )
    app.state.clock = clock
    app.state.hold_store = hold_store if hold_store is not None else RedisHoldStore(settings.REDIS_URL)
    resolvers = (
        tenant_resolvers
        if tenant_resolvers is not None
        else default_resolvers(settings, ClerkVerifier.from_settings(settings))
    )

    # Registered first = runs inside request_context, so tenant_id lands on the same log context.
    app.middleware("http")(tenant_context_middleware(resolvers))

    @app.middleware("http")
    async def request_context(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        trace_id = request.headers.get("x-request-id") or uuid.uuid4().hex
        clear_context()
        bind_context(trace_id=trace_id)
        start = time.perf_counter()
        response = await call_next(request)
        response.headers["x-request-id"] = trace_id
        if request.url.path not in ("/healthz", "/readyz"):
            log.info(
                "http.request",
                method=request.method,
                path=request.url.path,
                status=response.status_code,
                duration_ms=round((time.perf_counter() - start) * 1000, 1),
            )
        return response

    @app.get("/healthz", tags=["health"])
    async def healthz() -> dict[str, str]:
        """Liveness: the process is up. Never checks dependencies."""
        return {"status": "ok", "service": "api", "version": __version__, "git_sha": settings.GIT_SHA}

    @app.get("/readyz", tags=["health"])
    async def readyz() -> JSONResponse:
        """Readiness: every dependency answers. 503 if any check fails."""
        results = await run_checks(app.state.health_checks)
        ok = all(r.ok for r in results)
        body = {
            "status": "ok" if ok else "degraded",
            "checks": {r.name: {"ok": r.ok, "latency_ms": r.latency_ms, "error": r.error} for r in results},
        }
        return JSONResponse(body, status_code=200 if ok else 503)

    install_error_handlers(app)
    for module in (
        tenants_api,
        settings_api,
        people_api,
        crm_api,
        jobs_api,
        agent_api,
        retell_router,
        me_api,
        dashboard_api,
        tech_api,
        onboarding_api,
    ):
        app.include_router(module.router)
    return app
