"""Shared FastAPI dependencies for /v1 routers."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.tenant_context import require_tenant, tenant_db
from app.core.config.effective import ConfigCache, EffectiveConfig
from app.core.services import tenants as tenant_svc
from app.core.services.holds import HoldStore
from app.core.services.idempotency import request_hash, run_idempotent

TenantId = Annotated[uuid.UUID, Depends(require_tenant)]
# scope="function": commit (or rollback) before the response is sent, so a 2xx means the write is durable.
Db = Annotated[AsyncSession, Depends(tenant_db, scope="function")]


async def effective_config(request: Request, tenant_id: TenantId, db: Db) -> EffectiveConfig:
    cache: ConfigCache | None = getattr(request.app.state, "config_cache", None)
    return await tenant_svc.get_effective_config(db, tenant_id, cache)


def hold_store(request: Request) -> HoldStore | None:
    store: HoldStore | None = getattr(request.app.state, "hold_store", None)
    return store


def now(request: Request) -> datetime:
    """Current time from `app.state.clock` (tests freeze it); defaults to the wall clock."""
    clock: Callable[[], datetime] | None = getattr(request.app.state, "clock", None)
    return clock() if clock is not None else datetime.now(UTC)


Cfg = Annotated[EffectiveConfig, Depends(effective_config)]
Now = Annotated[datetime, Depends(now)]
Holds = Annotated[HoldStore | None, Depends(hold_store)]


async def idempotent(
    request: Request,
    db: AsyncSession,
    tenant_id: uuid.UUID,
    body: BaseModel | dict[str, Any] | None,
    fn: Callable[[], Awaitable[Any]],
    status_code: int = 200,
) -> JSONResponse:
    """Run a mutation once per `Idempotency-Key`; replays return the stored response."""
    payload = body.model_dump(mode="json") if isinstance(body, BaseModel) else body

    async def run() -> tuple[int, Any]:
        return status_code, jsonable_encoder(await fn())

    status, out, replayed = await run_idempotent(
        db,
        tenant_id,
        request.headers.get("idempotency-key"),
        request_hash(request.method, request.url.path, payload),
        run,
    )
    headers = {"idempotent-replayed": "true"} if replayed else {}
    return JSONResponse(out, status_code=status, headers=headers)


def page[T](items: list[T], limit: int, cursor_of: Callable[[T], uuid.UUID]) -> dict[str, Any]:
    """Cursor pagination over uuid7 ids (newest first). Callers fetch limit+1 rows."""
    more = len(items) > limit
    items = items[:limit]
    return {"items": items, "next_cursor": str(cursor_of(items[-1])) if more and items else None}


async def list_page(
    db: AsyncSession, stmt: Any, model: Any, limit: int, cursor: uuid.UUID | None
) -> dict[str, Any]:
    """Newest first by uuid7 id; `cursor` is the last id of the previous page."""
    if cursor is not None:
        stmt = stmt.where(model.id < cursor)
    rows = list((await db.scalars(stmt.order_by(model.id.desc()).limit(limit + 1))).all())
    return page(rows, limit, lambda r: r.id)


Limit = Annotated[int, Query(ge=1, le=200)]
