"""Read models for the dashboards (BUILD_SPEC 14): home, technician day, billing summary, live events."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.models import Call, Callback, Job, OutboxEvent, Plan, Technician, Tenant, Transfer, UsageCost
from app.core.services.errors import NotFound

AI_SOURCES = ("call", "chat", "sms", "lead")
OPEN_JOB = ("new", "scheduled", "dispatched", "in_progress")


def day_bounds(now: datetime, tz: str) -> tuple[datetime, datetime]:
    local = now.astimezone(ZoneInfo(tz))
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


async def _count(db: AsyncSession, stmt: Any) -> int:
    return int(await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)


async def home(db: AsyncSession, tz: str, now: datetime) -> dict[str, Any]:
    start, end = day_bounds(now, tz)
    month = start.replace(day=1)
    calls_today = select(Call.id).where(Call.created_at >= start, Call.created_at < end)
    emergencies = calls_today.where(Call.triage_level.in_(("safety", "urgent")))
    bookings = select(Job.id).where(Job.created_at >= start, Job.created_at < end, Job.source.in_(AI_SOURCES))
    visits = select(Job.id).where(Job.window_start >= start, Job.window_start < end, Job.status.in_(OPEN_JOB))
    callbacks = select(Callback.id).where(Callback.status == "open")
    value = func.coalesce(Job.invoiced_value_cents, Job.estimated_value_cents, 0)
    recovered = await db.scalar(
        select(func.coalesce(func.sum(value), 0)).where(
            Job.status == "completed", Job.completed_at >= month, Job.source.in_(AI_SOURCES)
        )
    )
    recent = (await db.scalars(select(Call).order_by(Call.created_at.desc()).limit(8))).all()
    return {
        "calls_today": await _count(db, calls_today),
        "emergencies_today": await _count(db, emergencies),
        "bookings_today": await _count(db, bookings),
        "visits_today": await _count(db, visits),
        "open_callbacks": await _count(db, callbacks),
        "revenue_recovered_cents_month": int(recovered or 0),
        "recent_calls": list(recent),
    }


async def technician_for_user(db: AsyncSession, user_id: uuid.UUID) -> Technician | None:
    tech: Technician | None = await db.scalar(select(Technician).where(Technician.user_id == user_id))
    return tech


async def tech_jobs(db: AsyncSession, tech_id: uuid.UUID, tz: str, now: datetime) -> list[Job]:
    """Today's visits plus anything still open from before (so nothing falls off the list)."""
    start, end = day_bounds(now, tz)
    rows = await db.scalars(
        select(Job)
        .where(
            Job.technician_id == tech_id,
            or_(
                (Job.window_start >= start) & (Job.window_start < end),
                Job.status.in_(("dispatched", "in_progress")),
            ),
            Job.status != "cancelled",
        )
        .order_by(Job.window_start)
    )
    return list(rows.all())


async def tech_job(db: AsyncSession, tech_id: uuid.UUID, job_id: uuid.UUID) -> Job:
    job = await db.get(Job, job_id)
    if job is None or job.technician_id != tech_id:
        raise NotFound("job not found")
    return job


async def tech_transfers(db: AsyncSession, tech: Technician, now: datetime) -> list[tuple[Transfer, Call]]:
    rows = await db.execute(
        select(Transfer, Call)
        .join(Call, Call.id == Transfer.call_id)
        .where(
            or_(Transfer.technician_id == tech.id, Transfer.target_e164 == tech.phone),
            Transfer.created_at >= now - timedelta(days=7),
        )
        .order_by(Transfer.created_at.desc())
        .limit(20)
    )
    return [(t, c) for t, c in rows.all()]


async def billing(db: AsyncSession, tenant_id: uuid.UUID, tz: str, now: datetime) -> dict[str, Any]:
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        raise NotFound("tenant not found")
    plan = await db.get(Plan, tenant.plan_id) if tenant.plan_id else None
    month = day_bounds(now, tz)[0].replace(day=1)
    rows = await db.execute(
        select(UsageCost.component, func.sum(UsageCost.cost_micros), func.sum(UsageCost.quantity))
        .where(UsageCost.occurred_at >= month)
        .group_by(UsageCost.component)
    )
    usage = {
        c: {"cost_cents": round(int(m or 0) / 10_000), "quantity": float(q or 0)} for c, m, q in rows.all()
    }
    minutes = await db.scalar(
        select(func.coalesce(func.sum(Call.duration_s), 0)).where(Call.created_at >= month)
    )
    return {
        "plan": {"code": plan.code, "name": plan.name, "included_minutes": plan.included_minutes}
        if plan
        else None,
        "status": tenant.status,
        "period_start": month,
        "minutes_used": round(int(minutes or 0) / 60, 1),
        "usage": usage,
        "stripe_customer": bool(tenant.stripe_customer_id),
        "billing_status": tenant.billing_status,
        "trial_ends_at": tenant.trial_ends_at,
        "grace_until": tenant.grace_until,
    }


async def events_after(db: AsyncSession, after: uuid.UUID | None, limit: int = 100) -> list[OutboxEvent]:
    stmt = select(OutboxEvent).order_by(OutboxEvent.id).limit(limit)
    if after is not None:
        stmt = stmt.where(OutboxEvent.id > after)
    return list((await db.scalars(stmt)).all())


async def latest_event_id(db: AsyncSession) -> uuid.UUID | None:
    eid: uuid.UUID | None = await db.scalar(select(OutboxEvent.id).order_by(OutboxEvent.id.desc()).limit(1))
    return eid
