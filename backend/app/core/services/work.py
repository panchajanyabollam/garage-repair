"""Conversations, interactions, calls, callbacks, jobs."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events.outbox import emit
from app.core.events.types import EventType
from app.core.models import Call, Callback, Conversation, Interaction, Job
from app.core.services.contacts import upsert_contact
from app.core.services.errors import Invalid, NotFound

JOB_STATUSES = {"new", "scheduled", "dispatched", "in_progress", "completed", "cancelled", "no_show"}
JOB_TRANSITIONS = {
    "new": {"scheduled", "cancelled"},
    "scheduled": {"dispatched", "in_progress", "completed", "cancelled", "no_show"},
    "dispatched": {"in_progress", "completed", "cancelled", "no_show", "scheduled"},
    "in_progress": {"completed", "cancelled"},
    "completed": set(),
    "cancelled": set(),
    "no_show": {"scheduled"},
}


async def start_conversation(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    channel: str,
    contact_id: uuid.UUID | None = None,
    config_version: str | None = None,
) -> Conversation:
    now = datetime.now(UTC)
    conv = Conversation(
        tenant_id=tenant_id,
        channel=channel,
        contact_id=contact_id,
        started_at=now,
        last_activity_at=now,
        config_version=config_version,
    )
    db.add(conv)
    await db.flush()
    return conv


async def add_interaction(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    conversation_id: uuid.UUID,
    *,
    direction: str,
    content: dict[str, Any],
    provider_ref: str | None = None,
    occurred_at: datetime | None = None,
) -> Interaction:
    conv = await db.get(Conversation, conversation_id)
    if conv is None:
        raise NotFound("conversation not found")
    at = occurred_at or datetime.now(UTC)
    item = Interaction(
        tenant_id=tenant_id,
        conversation_id=conversation_id,
        channel=conv.channel,
        direction=direction,
        content=content,
        provider_ref=provider_ref,
        occurred_at=at,
    )
    conv.last_activity_at = max(conv.last_activity_at, at)
    db.add(item)
    await db.flush()
    return item


async def upsert_call(db: AsyncSession, tenant_id: uuid.UUID, data: dict[str, Any]) -> tuple[Call, bool]:
    """Calls are keyed by provider_call_id; webhooks may arrive twice or out of order."""
    call = await db.scalar(select(Call).where(Call.provider_call_id == data["provider_call_id"]))
    created = call is None
    if call is None:
        call = Call(tenant_id=tenant_id, **data)
        db.add(call)
        await db.flush()
        await emit(db, tenant_id, EventType.CALL_STARTED, {"call_id": str(call.id)})
    else:
        for k, v in data.items():
            if v is not None:
                setattr(call, k, v)
    await db.flush()
    return call, created


async def update_call(
    db: AsyncSession, tenant_id: uuid.UUID, call_id: uuid.UUID, patch: dict[str, Any]
) -> Call:
    call = await db.get(Call, call_id)
    if call is None:
        raise NotFound("call not found")
    was_ended = call.ended_at is not None
    for k, v in patch.items():
        setattr(call, k, v)
    await db.flush()
    if not was_ended and call.ended_at is not None:
        await emit(
            db, tenant_id, EventType.CALL_COMPLETED, {"call_id": str(call.id), "outcome": call.outcome}
        )
    return call


async def create_callback(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    phone: str,
    reason: str,
    urgency: str = "routine",
    customer_name: str | None = None,
    preferred_time_text: str | None = None,
    due_at: datetime | None = None,
    conversation_id: uuid.UUID | None = None,
    language: str | None = None,
) -> Callback:
    if urgency not in ("safety", "urgent", "routine"):
        raise Invalid("urgency must be safety, urgent or routine")
    contact = await upsert_contact(db, tenant_id, phone=phone, name=customer_name, language=language)
    cb = Callback(
        tenant_id=tenant_id,
        contact_id=contact.id,
        conversation_id=conversation_id,
        reason=reason,
        urgency=urgency,
        preferred_time_text=preferred_time_text,
        due_at=due_at,
        status="open",
    )
    db.add(cb)
    await db.flush()
    await emit(
        db,
        tenant_id,
        EventType.CALLBACK_CREATED,
        {
            "callback_id": str(cb.id),
            "contact_id": str(contact.id),
            "urgency": urgency,
        },
    )
    return cb


async def update_callback(db: AsyncSession, callback_id: uuid.UUID, patch: dict[str, Any]) -> Callback:
    cb = await db.get(Callback, callback_id)
    if cb is None:
        raise NotFound("callback not found")
    status = patch.get("status")
    if status is not None and status not in ("open", "done", "cancelled"):
        raise Invalid("status must be open, done or cancelled")
    for k, v in patch.items():
        setattr(cb, k, v)
    if status == "done" and cb.completed_at is None:
        cb.completed_at = datetime.now(UTC)
    await db.flush()
    return cb


async def update_job(db: AsyncSession, tenant_id: uuid.UUID, job_id: uuid.UUID, patch: dict[str, Any]) -> Job:
    """Status changes follow JOB_TRANSITIONS. Cancel via scheduling.cancel_booking (frees the slot)."""
    job = await db.get(Job, job_id)
    if job is None:
        raise NotFound("job not found")
    new_status = patch.pop("status", None)
    if new_status is not None and new_status != job.status:
        if new_status not in JOB_TRANSITIONS.get(job.status, set()):
            raise Invalid(f"cannot change job from {job.status} to {new_status}")
        if new_status == "cancelled":
            raise Invalid("use DELETE /v1/bookings/{job_id} to cancel a booked job")
        job.status = new_status
        if new_status == "completed":
            job.completed_at = datetime.now(UTC)
            await emit(db, tenant_id, EventType.JOB_COMPLETED, {"job_id": str(job.id)})
    changed = sorted(k for k, v in patch.items() if getattr(job, k) != v)
    for k, v in patch.items():
        setattr(job, k, v)
    await db.flush()
    if changed or new_status is not None:
        await emit(db, tenant_id, EventType.JOB_UPDATED, {"job_id": str(job.id), "fields": changed})
    return job
