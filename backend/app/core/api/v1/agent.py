"""/v1/agent/*: the agent's typed tools (spec 6, 8.2). Same services, compact LLM-friendly responses.

Service token with scope "agent" required. The agent never touches the database directly.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select

from app.core.api.deps import Cfg, Db, Holds, TenantId, idempotent
from app.core.auth.service_tokens import require_scope
from app.core.models import Job
from app.core.schemas.common import BookingIn, CallbackIn, In, Urgency
from app.core.services import contacts as contact_svc
from app.core.services import people, scheduling, work
from app.core.services.scheduling import load_calendar, window_label

router = APIRouter(prefix="/v1/agent", tags=["agent"], dependencies=[Depends(require_scope("agent"))])


class AvailabilityQuery(In):
    urgency: Urgency = "routine"
    preferred_date: date | None = None


class LookupIn(In):
    phone: str


class JobRef(In):
    job_id: UUID


class RescheduleAgentIn(In):
    job_id: UUID
    window_start: datetime
    hold_token: str | None = None


class AgentContext(BaseModel):
    company_name: str
    agent_name: str
    languages: list[str]
    timezone: str
    open_now: bool
    oncall_available: bool
    job_types: list[str]
    config_version: str


@router.get("/context", response_model=AgentContext)
async def context(db: Db, cfg: Cfg) -> AgentContext:
    cal = await load_calendar(db, cfg)
    return AgentContext(
        company_name=cfg.company_name,
        agent_name=cfg.agent_name,
        languages=cfg.languages,
        timezone=cfg.timezone,
        open_now=cal.is_open(datetime.now(UTC)),
        oncall_available=bool(await people.current_oncall(db)),
        job_types=cfg.pack.job_codes,
        config_version=cfg.config_version,
    )


@router.post("/check_availability")
async def check_availability(body: AvailabilityQuery, db: Db, cfg: Cfg, holds: Holds) -> dict[str, Any]:
    windows = await scheduling.availability(
        db, cfg, holds, urgency=body.urgency, preferred_date=body.preferred_date, limit=4
    )
    return {
        "windows": [
            {"window_start": w.start.isoformat(), "label": w.label, "hold_token": w.hold_token}
            for w in windows
        ],
        "note": "" if windows else "no open windows; offer a callback",
    }


@router.post("/create_booking", status_code=201)
async def create_booking(
    request: Request, body: BookingIn, tenant_id: TenantId, db: Db, cfg: Cfg, holds: Holds
) -> JSONResponse:
    async def run() -> Any:
        job = await scheduling.create_booking(db, cfg, holds, **body.model_dump())
        assert job.window_start and job.window_end
        return {
            "booking_id": str(job.id),
            "job_type": job.job_type,
            "window": window_label(job.window_start, job.window_end, ZoneInfo(cfg.timezone)),
        }

    return await idempotent(request, db, tenant_id, body, run, status_code=201)


@router.post("/schedule_callback", status_code=201)
async def schedule_callback(request: Request, body: CallbackIn, tenant_id: TenantId, db: Db) -> JSONResponse:
    async def run() -> Any:
        cb = await work.create_callback(db, tenant_id, **body.model_dump())
        return {"callback_id": str(cb.id), "status": cb.status}

    return await idempotent(request, db, tenant_id, body, run, status_code=201)


@router.post("/lookup_contact")
async def lookup_contact(body: LookupIn, db: Db, cfg: Cfg) -> dict[str, Any]:
    contact = await contact_svc.find_by_phone(db, body.phone)
    if contact is None:
        return {"found": False}
    jobs = (
        await db.scalars(
            select(Job)
            .where(Job.contact_id == contact.id, Job.status.in_(["new", "scheduled", "dispatched"]))
            .order_by(Job.window_start)
        )
    ).all()
    tz = ZoneInfo(cfg.timezone)
    return {
        "found": True,
        "name": contact.name,
        "language": contact.language,
        "upcoming_jobs": [
            {
                "job_id": str(j.id),
                "job_type": j.job_type,
                "window": window_label(j.window_start, j.window_end, tz)
                if j.window_start and j.window_end
                else None,
            }
            for j in jobs
        ],
    }


@router.post("/cancel_booking")
async def cancel_booking(
    request: Request, body: JobRef, tenant_id: TenantId, db: Db, cfg: Cfg
) -> JSONResponse:
    async def run() -> Any:
        job = await scheduling.cancel_booking(db, cfg, body.job_id, reason="caller request")
        return {"booking_id": str(job.id), "status": job.status}

    return await idempotent(request, db, tenant_id, body, run)


@router.post("/reschedule_booking")
async def reschedule_booking(
    request: Request, body: RescheduleAgentIn, tenant_id: TenantId, db: Db, cfg: Cfg, holds: Holds
) -> JSONResponse:
    async def run() -> Any:
        job = await scheduling.reschedule_booking(
            db, cfg, holds, body.job_id, window_start=body.window_start, hold_token=body.hold_token
        )
        assert job.window_start and job.window_end
        return {
            "booking_id": str(job.id),
            "window": window_label(job.window_start, job.window_end, ZoneInfo(cfg.timezone)),
        }

    return await idempotent(request, db, tenant_id, body, run)


@router.get("/oncall")
async def oncall(db: Db) -> dict[str, Any]:
    """Ring list for transfers, in order. Phone numbers are needed by the voice channel to transfer."""
    techs = await people.current_oncall(db)
    return {"ring_list": [{"technician_id": str(t.id), "name": t.name, "phone": t.phone} for t in techs]}
