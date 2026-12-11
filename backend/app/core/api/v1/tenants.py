"""`/v1/tenants/me` and `/v1/config/effective`. Thin: services do the work."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.principal import Staff
from app.core.auth.tenant_context import require_tenant, tenant_db
from app.core.config.effective import ConfigCache
from app.core.schemas.tenants import EffectiveConfigOut, TenantOut
from app.core.services import tenants as svc

router = APIRouter(prefix="/v1", tags=["tenants"], dependencies=[Staff])

TenantId = Annotated[uuid.UUID, Depends(require_tenant)]
Db = Annotated[AsyncSession, Depends(tenant_db)]


@router.get("/tenants/me", response_model=TenantOut)
async def get_me(tenant_id: TenantId, db: Db) -> TenantOut:
    try:
        tenant = await svc.get_tenant(db, tenant_id)
    except LookupError as exc:
        raise HTTPException(404, "tenant not found") from exc
    return TenantOut.model_validate(tenant, from_attributes=True)


@router.get("/config/effective", response_model=EffectiveConfigOut)
async def get_effective(request: Request, tenant_id: TenantId, db: Db) -> EffectiveConfigOut:
    cache: ConfigCache | None = getattr(request.app.state, "config_cache", None)
    try:
        config = await svc.get_effective_config(db, tenant_id, cache)
    except LookupError as exc:
        raise HTTPException(404, "tenant not found") from exc
    return EffectiveConfigOut(config_version=config.config_version, config=config)
