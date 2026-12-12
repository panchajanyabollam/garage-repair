"""/v1/jobs, /v1/availability, /v1/bookings."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.core.api.deps import Cfg, Db, Holds, Limit, Now, TenantId, idempotent, list_page
from app.core.auth.principal import Staff
from app.core.models import Job
from app.core.schemas.common import (
    AvailabilityOut,
    BookingIn,
    JobOut,
    JobPatch,
    Page,
    RescheduleIn,
    Urgency,
    WindowOut,
)
from app.core.services import people, scheduling, work

router = APIRouter(prefix="/v1", tags=["jobs"], dependencies=[Staff])


@router.get("/jobs", response_model=Page[JobOut])
async def list_jobs(
    db: Db,
    limit: Limit = 50,
    cursor: UUID | None = None,
    status: str | None = None,
    technician_id: UUID | None = None,
    window_from: datetime | None = None,
    window_to: datetime | None = None,
) -> dict[str, Any]:
    stmt = select(Job)
    if status:
        stmt = stmt.where(Job.status == status)
    if technician_id:
        stmt = stmt.where(Job.technician_id == technician_id)
    if window_from:
        stmt = stmt.where(Job.window_start >= window_from)
    if window_to:
        stmt = stmt.where(Job.window_start < window_to)
    return await list_page(db, stmt, Job, limit, cursor)


@router.get("/jobs/{job_id}", response_model=JobOut)
async def get_job(job_id: UUID, db: Db) -> Job:
    return await people.get_or_404(db, Job, job_id, "job")


@router.patch("/jobs/{job_id}", response_model=JobOut)
async def patch_job(
    request: Request, job_id: UUID, body: JobPatch, tenant_id: TenantId, db: Db
) -> JSONResponse:
    async def run() -> Any:
        return JobOut.model_validate(
            await work.update_job(db, tenant_id, job_id, body.model_dump(exclude_unset=True))
        )

    return await idempotent(request, db, tenant_id, body, run)


@router.get("/availability", response_model=AvailabilityOut)
async def get_availability(
    db: Db,
    cfg: Cfg,
    holds: Holds,
    now: Now,
    urgency: Urgency = "routine",
    preferred_date: date | None = None,
    limit: int = 4,
) -> AvailabilityOut:
    windows = await scheduling.availability(
        db, cfg, holds, urgency=urgency, preferred_date=preferred_date, limit=min(max(limit, 1), 20), now=now
    )
    return AvailabilityOut(
        windows=[
            WindowOut(window_start=w.start, window_end=w.end, label=w.label, hold_token=w.hold_token)
            for w in windows
        ],
        note="" if windows else "no open windows in range; offer a callback",
    )


@router.post("/bookings", response_model=JobOut, status_code=201)
async def create_booking(
    request: Request, body: BookingIn, tenant_id: TenantId, db: Db, cfg: Cfg, holds: Holds, now: Now
) -> JSONResponse:
    async def run() -> Any:
        job = await scheduling.create_booking(db, cfg, holds, **body.model_dump(), now=now)
        return JobOut.model_validate(job)

    return await idempotent(request, db, tenant_id, body, run, status_code=201)


@router.post("/bookings/{job_id}/reschedule", response_model=JobOut)
async def reschedule(
    request: Request,
    job_id: UUID,
    body: RescheduleIn,
    tenant_id: TenantId,
    db: Db,
    cfg: Cfg,
    holds: Holds,
    now: Now,
) -> JSONResponse:
    async def run() -> Any:
        job = await scheduling.reschedule_booking(
            db, cfg, holds, job_id, window_start=body.window_start, hold_token=body.hold_token, now=now
        )
        return JobOut.model_validate(job)

    return await idempotent(request, db, tenant_id, body, run)


@router.delete("/bookings/{job_id}", response_model=JobOut)
async def cancel(request: Request, job_id: UUID, tenant_id: TenantId, db: Db, cfg: Cfg) -> JSONResponse:
    async def run() -> Any:
        return JobOut.model_validate(await scheduling.cancel_booking(db, cfg, job_id))

    return await idempotent(request, db, tenant_id, None, run)
