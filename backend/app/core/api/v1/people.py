"""/v1/users, /v1/technicians, /v1/oncall."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.api.deps import Db, Limit, Now, TenantId, idempotent, list_page
from app.core.auth.principal import Owner, Staff
from app.core.models import OncallSchedule, Technician, Tenant, User
from app.core.schemas.common import (
    OncallCurrentOut,
    OncallShiftIn,
    OncallShiftOut,
    OncallToggleIn,
    Page,
    TechnicianIn,
    TechnicianOut,
    TechnicianPatch,
    UserIn,
    UserOut,
    UserPatch,
)
from app.core.services import billing, people, verification

router = APIRouter(prefix="/v1", tags=["people"], dependencies=[Staff])


@router.get("/users", response_model=Page[UserOut])
async def list_users(db: Db, limit: Limit = 50, cursor: UUID | None = None) -> dict[str, Any]:
    return await list_page(db, select(User), User, limit, cursor)


@router.post("/users", response_model=UserOut, status_code=201, dependencies=[Owner])
async def create_user(request: Request, body: UserIn, tenant_id: TenantId, db: Db) -> JSONResponse:
    async def run() -> Any:
        tenant = await db.get(Tenant, tenant_id)
        if tenant is not None:
            await billing.check_limit(db, tenant, "users", await people.count_users(db))
        return UserOut.model_validate(await people.create_user(db, tenant_id, body.model_dump()))

    return await idempotent(request, db, tenant_id, body, run, status_code=201)


@router.get("/users/{user_id}", response_model=UserOut)
async def get_user(user_id: UUID, db: Db) -> User:
    return await people.get_or_404(db, User, user_id, "user")


@router.patch("/users/{user_id}", response_model=UserOut, dependencies=[Owner])
async def patch_user(
    request: Request, user_id: UUID, body: UserPatch, tenant_id: TenantId, db: Db
) -> JSONResponse:
    async def run() -> Any:
        user = await people.get_or_404(db, User, user_id, "user")
        people.patch_user(user, body.model_dump(exclude_unset=True))
        await db.flush()
        return UserOut.model_validate(user)

    return await idempotent(request, db, tenant_id, body, run)


@router.get("/technicians", response_model=Page[TechnicianOut])
async def list_technicians(
    db: Db, limit: Limit = 50, cursor: UUID | None = None, active: bool | None = None
) -> dict[str, Any]:
    stmt = select(Technician)
    if active is not None:
        stmt = stmt.where(Technician.active.is_(active))
    return await list_page(db, stmt, Technician, limit, cursor)


@router.post("/technicians", response_model=TechnicianOut, status_code=201)
async def create_technician(
    request: Request, body: TechnicianIn, tenant_id: TenantId, db: Db
) -> JSONResponse:
    async def run() -> Any:
        return TechnicianOut.model_validate(await people.create_technician(db, tenant_id, body.model_dump()))

    return await idempotent(request, db, tenant_id, body, run, status_code=201)


@router.get("/technicians/{technician_id}", response_model=TechnicianOut)
async def get_technician(technician_id: UUID, db: Db) -> Technician:
    return await people.get_or_404(db, Technician, technician_id, "technician")


@router.patch("/technicians/{technician_id}", response_model=TechnicianOut)
async def patch_technician(
    request: Request, technician_id: UUID, body: TechnicianPatch, tenant_id: TenantId, db: Db
) -> JSONResponse:
    async def run() -> Any:
        tech = await people.get_or_404(db, Technician, technician_id, "technician")
        people.apply_patch(tech, body.model_dump(exclude_unset=True))
        await db.flush()
        return TechnicianOut.model_validate(tech)

    return await idempotent(request, db, tenant_id, body, run)


@router.get("/oncall/current", response_model=OncallCurrentOut)
async def oncall_current(db: Db) -> OncallCurrentOut:
    techs = await people.current_oncall(db)
    return OncallCurrentOut(ring_list=[TechnicianOut.model_validate(t) for t in techs])


@router.get("/oncall/schedule", response_model=list[OncallShiftOut])
async def oncall_schedule(db: Db) -> list[OncallSchedule]:
    return list((await db.scalars(select(OncallSchedule).order_by(OncallSchedule.starts_at))).all())


@router.post("/oncall/schedule", response_model=OncallShiftOut, status_code=201)
async def add_shift(request: Request, body: OncallShiftIn, tenant_id: TenantId, db: Db) -> JSONResponse:
    async def run() -> Any:
        shift = await people.add_oncall_shift(
            db, tenant_id, body.technician_id, body.starts_at, body.ends_at, body.priority
        )
        return OncallShiftOut.model_validate(shift)

    return await idempotent(request, db, tenant_id, body, run, status_code=201)


@router.post("/oncall/toggle", response_model=OncallCurrentOut)
async def toggle(request: Request, body: OncallToggleIn, tenant_id: TenantId, db: Db) -> JSONResponse:
    async def run() -> Any:
        await people.toggle_oncall(db, tenant_id, body.technician_id, body.on, body.note)
        techs = await people.current_oncall(db)
        return OncallCurrentOut(ring_list=[TechnicianOut.model_validate(t) for t in techs])

    return await idempotent(request, db, tenant_id, body, run)


# --- phone verification (start is POST /v1/voice/verify-phone: it places the call) ---------------


class VerifyCodeIn(BaseModel):
    code: str = Field(min_length=4, max_length=10)


class VerificationOut(BaseModel):
    id: UUID
    phone: str
    status: str
    expires_at: datetime


@router.get("/phone-verifications/verified", response_model=list[str])
async def verified_phones(db: Db) -> list[str]:
    """Numbers proven by a verification call (only these get live emergency transfers)."""
    return sorted(await verification.verified_numbers(db))


@router.post("/phone-verifications/{verification_id}/confirm", response_model=VerificationOut)
async def confirm_phone(verification_id: UUID, body: VerifyCodeIn, db: Db, now: Now) -> VerificationOut:
    # Not idempotent-keyed on purpose: each wrong code counts as a try.
    v = await verification.confirm(db, verification_id, body.code, now)
    return VerificationOut(id=v.id, phone=v.e164, status=v.status, expires_at=v.expires_at)
