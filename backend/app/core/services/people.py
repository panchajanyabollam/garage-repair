"""Users, technicians, business hours, holidays, on-call."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.models import BusinessHours, Holiday, OncallOverride, OncallSchedule, Technician, User
from app.core.services import verification
from app.core.services.contacts import normalize_phone
from app.core.services.errors import Invalid, NotFound

ROLES = {"owner", "office", "technician"}


async def get_or_404[T](db: AsyncSession, model: type[T], obj_id: uuid.UUID, label: str) -> T:
    obj = await db.get(model, obj_id)
    if obj is None:
        raise NotFound(f"{label} not found")
    return obj


def apply_patch(obj: object, patch: dict[str, Any]) -> None:
    for key, value in patch.items():
        setattr(obj, key, value)


async def count_users(db: AsyncSession) -> int:
    return int(await db.scalar(select(func.count(User.id))) or 0)


async def create_user(db: AsyncSession, tenant_id: uuid.UUID, data: dict[str, Any]) -> User:
    if data.get("role") not in ROLES:
        raise Invalid(f"role must be one of {sorted(ROLES)}")
    data = _with_e164(data)
    user = User(tenant_id=tenant_id, **data)
    db.add(user)
    await db.flush()
    return user


def _with_e164(data: dict[str, Any]) -> dict[str, Any]:
    """Phones are stored E.164 (transfers dial them as-is); blank clears the phone."""
    if "phone" not in data:
        return data
    raw = (data["phone"] or "").strip()
    return {**data, "phone": normalize_phone(raw) if raw else None}


def patch_user(user: User, patch: dict[str, Any]) -> None:
    if "role" in patch and patch["role"] not in ROLES:
        raise Invalid(f"role must be one of {sorted(ROLES)}")
    apply_patch(user, _with_e164(patch))


async def create_technician(db: AsyncSession, tenant_id: uuid.UUID, data: dict[str, Any]) -> Technician:
    tech = Technician(tenant_id=tenant_id, **data)
    db.add(tech)
    await db.flush()
    return tech


async def set_business_hours(
    db: AsyncSession, tenant_id: uuid.UUID, hours: list[tuple[int, time, time]]
) -> list[BusinessHours]:
    seen = set()
    for weekday, open_, close in hours:
        if not 0 <= weekday <= 6:
            raise Invalid("weekday must be 0 (Mon) to 6 (Sun)")
        if weekday in seen:
            raise Invalid(f"weekday {weekday} listed twice")
        if close <= open_:
            raise Invalid("close_time must be after open_time")
        seen.add(weekday)
    await db.execute(delete(BusinessHours))
    rows = [BusinessHours(tenant_id=tenant_id, weekday=w, open_time=o, close_time=c) for w, o, c in hours]
    db.add_all(rows)
    await db.flush()
    return rows


async def add_holiday(db: AsyncSession, tenant_id: uuid.UUID, day: date, label: str) -> Holiday:
    if await db.scalar(select(Holiday).where(Holiday.date == day)):
        raise Invalid(f"{day} is already a holiday")
    h = Holiday(tenant_id=tenant_id, date=day, label=label)
    db.add(h)
    await db.flush()
    return h


async def current_oncall(db: AsyncSession, at: datetime | None = None) -> list[Technician]:
    """Ordered ring list: manual overrides first, then scheduled shifts by priority. Active techs only."""
    at = at or datetime.now(UTC)
    overrides = (
        await db.scalars(
            select(Technician)
            .join(OncallOverride, OncallOverride.technician_id == Technician.id)
            .where(
                OncallOverride.starts_at <= at,
                or_(OncallOverride.ends_at.is_(None), OncallOverride.ends_at > at),
                Technician.active.is_(True),
            )
            .order_by(OncallOverride.starts_at.desc())
        )
    ).all()
    scheduled = (
        await db.scalars(
            select(Technician)
            .join(OncallSchedule, OncallSchedule.technician_id == Technician.id)
            .where(OncallSchedule.starts_at <= at, OncallSchedule.ends_at > at, Technician.active.is_(True))
            .order_by(OncallSchedule.priority, OncallSchedule.starts_at)
        )
    ).all()
    out: list[Technician] = []
    for tech in [*overrides, *scheduled]:
        if tech not in out:
            out.append(tech)
    return out


async def ring_list(
    db: AsyncSession, sequence: list[str], at: datetime | None = None
) -> list[dict[str, Any]]:
    """Who a live transfer rings, in transfer_policy.ring_sequence order: "oncall" is the current on-call
    technicians, "owner"/"office" the users with that role who have a phone. Each verified number rings
    once."""
    users = (await db.scalars(select(User).order_by(User.name))).all()
    verified = await verification.verified_numbers(db)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(entry: dict[str, Any]) -> None:
        # Only numbers proven by a verification call: a typo must never send an emergency to a stranger.
        if entry["phone"] and entry["phone"] in verified and entry["phone"] not in seen:
            seen.add(entry["phone"])
            out.append(entry)

    for role in sequence:
        if role == "oncall":
            for t in await current_oncall(db, at):
                add({"technician_id": str(t.id), "name": t.name, "phone": t.phone, "role": "oncall"})
        else:
            for u in users:
                if u.role == role:
                    add({"user_id": str(u.id), "name": u.name, "phone": u.phone, "role": role})
    return out


async def toggle_oncall(
    db: AsyncSession, tenant_id: uuid.UUID, technician_id: uuid.UUID, on: bool, note: str | None = None
) -> OncallOverride | None:
    """ "I'm on call now" switch. Turning off ends every open override for that tech."""
    await get_or_404(db, Technician, technician_id, "technician")
    now = datetime.now(UTC)
    open_overrides = (
        await db.scalars(
            select(OncallOverride).where(
                OncallOverride.technician_id == technician_id,
                or_(OncallOverride.ends_at.is_(None), OncallOverride.ends_at > now),
            )
        )
    ).all()
    for o in open_overrides:
        o.ends_at = now
    if not on:
        await db.flush()
        return None
    override = OncallOverride(tenant_id=tenant_id, technician_id=technician_id, starts_at=now, note=note)
    db.add(override)
    await db.flush()
    return override


async def add_oncall_shift(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    technician_id: uuid.UUID,
    starts_at: datetime,
    ends_at: datetime,
    priority: int = 1,
) -> OncallSchedule:
    await get_or_404(db, Technician, technician_id, "technician")
    if ends_at <= starts_at:
        raise Invalid("ends_at must be after starts_at")
    shift = OncallSchedule(
        tenant_id=tenant_id,
        technician_id=technician_id,
        starts_at=starts_at,
        ends_at=ends_at,
        priority=priority,
    )
    db.add(shift)
    await db.flush()
    return shift
