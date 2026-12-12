"""Technician app API (/tech PWA, BUILD_SPEC 14): my jobs today, status updates, on-call switch."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.core.api.deps import Cfg, Db, Now, TenantId, idempotent
from app.core.auth.principal import AnyUser, Principal
from app.core.config.effective import EffectiveConfig
from app.core.models import Contact, Job, Technician
from app.core.schemas.dashboard import (
    TechJobOut,
    TechOncallIn,
    TechOncallOut,
    TechStatusIn,
    TechTransferOut,
)
from app.core.services import dashboard, people, work

router = APIRouter(prefix="/v1/tech", tags=["tech"])


async def my_tech(db: Any, p: Principal) -> Technician:
    tech = await dashboard.technician_for_user(db, p.user_id) if p.user_id else None
    if tech is None:
        raise HTTPException(403, "you are not set up as a technician")
    return tech


async def _out(db: Any, cfg: EffectiveConfig, job: Job) -> TechJobOut:
    contact = await db.get(Contact, job.contact_id) if job.contact_id else None
    a = job.address or {}
    addr = ", ".join(str(a[k]) for k in ("line1", "city", "state", "zip") if a.get(k))
    try:
        label = cfg.pack.job_type(job.job_type).label.en
    except (KeyError, LookupError):
        label = job.job_type
    out = TechJobOut.model_validate(job)
    out.customer_name = contact.name if contact else None
    out.customer_phone = next(iter(contact.phones or []), None) if contact else None
    out.maps_url = f"https://www.google.com/maps/search/?api=1&query={quote_plus(addr)}" if addr else None
    out.job_type_label = label
    return out


@router.get("/jobs", response_model=list[TechJobOut])
async def my_jobs(db: Db, cfg: Cfg, now: Now, p: AnyUser) -> list[TechJobOut]:
    tech = await my_tech(db, p)
    return [await _out(db, cfg, j) for j in await dashboard.tech_jobs(db, tech.id, cfg.timezone, now)]


@router.get("/jobs/{job_id}", response_model=TechJobOut)
async def my_job(job_id: UUID, db: Db, cfg: Cfg, p: AnyUser) -> TechJobOut:
    tech = await my_tech(db, p)
    return await _out(db, cfg, await dashboard.tech_job(db, tech.id, job_id))


@router.post("/jobs/{job_id}/status", response_model=TechJobOut)
async def set_status(
    request: Request,
    job_id: UUID,
    body: TechStatusIn,
    tenant_id: TenantId,
    db: Db,
    cfg: Cfg,
    p: AnyUser,
) -> JSONResponse:
    async def run() -> Any:
        tech = await my_tech(db, p)
        await dashboard.tech_job(db, tech.id, job_id)  # 404 unless it's mine
        job = await work.update_job(db, tenant_id, job_id, body.model_dump(exclude_none=True))
        return await _out(db, cfg, job)

    return await idempotent(request, db, tenant_id, body, run)


@router.get("/oncall", response_model=TechOncallOut)
async def my_oncall(db: Db, p: AnyUser) -> dict[str, bool]:
    tech = await my_tech(db, p)
    return {"on_call": any(t.id == tech.id for t in await people.current_oncall(db))}


@router.post("/oncall", response_model=TechOncallOut)
async def set_oncall(
    request: Request, body: TechOncallIn, tenant_id: TenantId, db: Db, p: AnyUser
) -> JSONResponse:
    async def run() -> Any:
        tech = await my_tech(db, p)
        await people.toggle_oncall(db, tenant_id, tech.id, body.on, note="tech app")
        return {"on_call": any(t.id == tech.id for t in await people.current_oncall(db))}

    return await idempotent(request, db, tenant_id, body, run)


@router.get("/transfers", response_model=list[TechTransferOut])
async def my_transfers(db: Db, now: Now, p: AnyUser) -> list[dict[str, Any]]:
    tech = await my_tech(db, p)
    return [
        {"call_id": c.id, "at": t.created_at, "status": t.status, "caller": c.from_e164, "summary": c.summary}
        for t, c in await dashboard.tech_transfers(db, tech, now)
    ]
