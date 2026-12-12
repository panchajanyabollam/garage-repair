"""Tenant context: every request resolves a tenant before touching data (spec 5.6).

Resolvers run in order; the first that returns a tenant wins. Phase 1 ships the dev header resolver
(local/test only). Later phases add: Clerk org -> tenant (6), service token claim (2), dialled number (4),
widget key (11), webhook path (4/10).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextvars import ContextVar

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.session import tenant_session
from app.observability.logging import bind_context
from app.settings import Settings

TenantResolver = Callable[[Request], Awaitable[uuid.UUID | None]]

current_tenant: ContextVar[uuid.UUID | None] = ContextVar("current_tenant", default=None)

DEV_TENANT_HEADER = "x-tenant-id"


def dev_header_resolver(settings: Settings) -> TenantResolver:
    """`X-Tenant-ID: <uuid>`. Never enabled in staging or production."""

    async def resolve(request: Request) -> uuid.UUID | None:
        if settings.is_deployed:
            return None
        raw = request.headers.get(DEV_TENANT_HEADER)
        if not raw:
            return None
        try:
            return uuid.UUID(raw)
        except ValueError as exc:
            raise HTTPException(400, "invalid tenant id") from exc

    return resolve


async def resolve_tenant(request: Request, resolvers: list[TenantResolver]) -> uuid.UUID | None:
    for resolver in resolvers:
        tenant_id = await resolver(request)
        if tenant_id is not None:
            return tenant_id
    return None


def require_tenant(request: Request) -> uuid.UUID:
    tenant_id: uuid.UUID | None = getattr(request.state, "tenant_id", None)
    if tenant_id is None:
        raise HTTPException(401, "tenant could not be resolved")
    return tenant_id


async def tenant_db(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: a transaction scoped to the request's tenant (RLS)."""
    tenant_id = require_tenant(request)
    engine = getattr(request.app.state, "db_engine", None)
    async with tenant_session(tenant_id, engine) as session:
        yield session


def tenant_context_middleware(
    resolvers: list[TenantResolver],
) -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    async def middleware(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        try:
            tenant_id = await resolve_tenant(request, resolvers)
        except HTTPException as exc:
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        request.state.tenant_id = tenant_id
        token = current_tenant.set(tenant_id)
        if tenant_id is not None:
            bind_context(tenant_id=str(tenant_id))
        try:
            return await call_next(request)
        finally:
            current_tenant.reset(token)

    return middleware
