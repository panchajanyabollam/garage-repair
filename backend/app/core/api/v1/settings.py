"""/v1/settings, /v1/business-hours, /v1/holidays."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select

from app.core.api.deps import Db, TenantId, idempotent
from app.core.auth.principal import Staff
from app.core.config.effective import ConfigCache
from app.core.models import BusinessHours, Holiday
from app.core.schemas.common import HolidayIn, HolidayOut, HoursItem, HoursOut, SettingsPatch
from app.core.schemas.tenants import EffectiveConfigOut
from app.core.services import people, scheduling
from app.core.services import tenants as tenant_svc
from app.core.services.errors import NotFound

router = APIRouter(prefix="/v1", tags=["settings"], dependencies=[Staff])


@router.get("/settings", response_model=EffectiveConfigOut)
async def get_settings(request: Request, tenant_id: TenantId, db: Db) -> EffectiveConfigOut:
    cfg = await tenant_svc.get_effective_config(db, tenant_id, request.app.state.config_cache)
    return EffectiveConfigOut(config_version=cfg.config_version, config=cfg)


@router.patch("/settings", response_model=EffectiveConfigOut)
async def patch_settings(request: Request, body: SettingsPatch, tenant_id: TenantId, db: Db) -> JSONResponse:
    cache: ConfigCache | None = request.app.state.config_cache

    async def run() -> Any:
        cfg = await tenant_svc.update_tenant_settings(
            db,
            tenant_id,
            settings_patch=body.settings,
            policies_patch=body.policies,
            business_shape=body.business_shape,
            timezone=body.timezone,
            actor="api",
            cache=cache,
        )
        return EffectiveConfigOut(config_version=cfg.config_version, config=cfg)

    return await idempotent(request, db, tenant_id, body, run)


@router.get("/business-hours", response_model=list[HoursOut])
async def get_hours(db: Db) -> list[Any]:
    """Stored hours, or the starting hours the calendar uses when none are stored."""
    rows = list((await db.scalars(select(BusinessHours).order_by(BusinessHours.weekday))).all())
    if rows:
        return rows
    return [HoursOut(weekday=w, open_time=o, close_time=c) for w, o, c in scheduling.DEFAULT_HOURS]


@router.put("/business-hours", response_model=list[HoursOut])
async def put_hours(request: Request, body: list[HoursItem], tenant_id: TenantId, db: Db) -> JSONResponse:
    async def run() -> Any:
        rows = await people.set_business_hours(
            db, tenant_id, [(h.weekday, h.open_time, h.close_time) for h in body]
        )
        return [HoursOut.model_validate(r) for r in rows]

    return await idempotent(request, db, tenant_id, [h.model_dump(mode="json") for h in body], run)  # type: ignore[arg-type]


@router.get("/holidays", response_model=list[HolidayOut])
async def list_holidays(db: Db) -> list[Holiday]:
    return list((await db.scalars(select(Holiday).order_by(Holiday.date))).all())


@router.post("/holidays", response_model=HolidayOut, status_code=201)
async def add_holiday(request: Request, body: HolidayIn, tenant_id: TenantId, db: Db) -> JSONResponse:
    async def run() -> Any:
        return HolidayOut.model_validate(await people.add_holiday(db, tenant_id, body.date, body.label))

    return await idempotent(request, db, tenant_id, body, run, status_code=201)


@router.delete("/holidays/{holiday_id}", status_code=204)
async def delete_holiday(holiday_id: UUID, db: Db) -> None:
    res = await db.execute(delete(Holiday).where(Holiday.id == holiday_id))
    if res.rowcount == 0:  # type: ignore[attr-defined]
        raise NotFound("holiday not found")
