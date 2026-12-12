"""Post-call data for workers (BUILD_SPEC 11): call briefs, summaries, recipients, notifications, costs.

Workers (layer 4) read and write only through these functions inside `tenant_session`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config.effective import EffectiveConfig
from app.core.events.outbox import emit
from app.core.events.types import EventType
from app.core.models import (
    Call,
    Callback,
    Contact,
    Conversation,
    Interaction,
    Job,
    Notification,
    PhoneNumber,
    Transfer,
    UsageCost,
    User,
)
from app.core.services import people
from app.core.services.scheduling import window_label


@dataclass(frozen=True)
class Recipient:
    role: str  # owner|office|oncall
    name: str
    email: str | None
    phone: str | None
    lang: str


def _label(job: Job, tz: ZoneInfo, lang: str) -> str | None:
    if job.window_start and job.window_end:
        return window_label(job.window_start, job.window_end, tz, lang)
    return None


async def call_brief(db: AsyncSession, cfg: EffectiveConfig, call_id: uuid.UUID) -> dict[str, Any] | None:
    """Everything a summary or notification needs about one call, as plain data."""
    call = await db.get(Call, call_id)
    if call is None:
        return None
    tz = ZoneInfo(cfg.timezone)
    lang = cfg.locale_default if cfg.locale_default in ("en", "es") else "en"
    contact = await db.get(Contact, call.contact_id) if call.contact_id else None
    turns: list[dict[str, str]] = []
    outcome: dict[str, Any] = {}
    jobs: list[Job] = []
    callbacks: list[Callback] = []
    if call.conversation_id:
        rows = (
            await db.scalars(
                select(Interaction)
                .where(Interaction.conversation_id == call.conversation_id)
                .order_by(Interaction.occurred_at)
            )
        ).all()
        for r in rows:
            c = r.content or {}
            if c.get("type") == "turn" and c.get("text"):
                turns.append({"role": c.get("role", "?"), "text": c["text"]})
            elif c.get("type") == "outcome":
                outcome = c
        jobs = list(
            (await db.scalars(select(Job).where(Job.source_conversation_id == call.conversation_id))).all()
        )
        callbacks = list(
            (await db.scalars(select(Callback).where(Callback.conversation_id == call.conversation_id))).all()
        )
        if contact is None:
            conv = await db.get(Conversation, call.conversation_id)
            if conv and conv.contact_id:
                contact = await db.get(Contact, conv.contact_id)
        if contact is None and (jobs or callbacks):
            cid = (jobs[0].contact_id if jobs else None) or (callbacks[0].contact_id if callbacks else None)
            contact = await db.get(Contact, cid) if cid else None
    if not turns:  # e.g. fallback-agent calls: Retell's transcript
        for u in call.transcript or []:
            role = "caller" if u.get("role") == "user" else "agent"
            turns.append({"role": role, "text": str(u.get("content", ""))})
    transfers = list((await db.scalars(select(Transfer).where(Transfer.call_id == call.id))).all())
    return {
        "call_id": str(call.id),
        "provider_call_id": call.provider_call_id,
        "company": cfg.company_name,
        "lang": lang,
        "timezone": cfg.timezone,
        "started_at": call.started_at.astimezone(tz).strftime("%a %b %-d, %-I:%M %p")
        if call.started_at
        else None,
        "duration_s": call.duration_s,
        "caller_phone": call.from_e164,
        "caller_name": contact.name if contact else None,
        "caller_language": call.language or outcome.get("language"),
        "triage_level": call.triage_level or outcome.get("triage_level") or "routine",
        "outcome": call.outcome or outcome.get("outcome") or "ended",
        "flags": {
            k: v for k, v in (call.flags or {}).items() if k in ("reconciled", "handled_by", "web_call")
        },
        "turns": turns,
        "jobs": [
            {
                "job_id": str(j.id),
                "job_type": j.job_type,
                "job_type_label": _job_label(cfg, j.job_type, lang),
                "urgency": j.urgency,
                "window": _label(j, tz, lang),
                "address": _addr(j.address),
                "status": j.status,
                "notes": j.notes,
            }
            for j in jobs
        ],
        "callbacks": [
            {
                "callback_id": str(c.id),
                "reason": c.reason,
                "urgency": c.urgency,
                "when": c.preferred_time_text,
            }
            for c in callbacks
        ],
        "transfers": [{"to": t.target_e164, "status": t.status} for t in transfers],
        "summary": call.summary,
    }


def _job_label(cfg: EffectiveConfig, code: str, lang: str) -> str:
    try:
        jt = cfg.pack.job_type(code)
    except StopIteration:
        return code
    return str(getattr(jt.label, lang, None) or jt.label.en)


def _addr(a: dict[str, Any] | None) -> str | None:
    if not a:
        return None
    return ", ".join(str(a[k]) for k in ("line1", "city", "zip") if a.get(k)) or None


async def save_summary(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    call_id: uuid.UUID,
    *,
    summary: str,
    sentiment: str | None,
    meta: dict[str, Any],
) -> bool:
    """Store the summary; emit `call.summarized` the first time only. Returns whether it was new."""
    call = await db.get(Call, call_id)
    if call is None:
        return False
    first = not (call.flags or {}).get("summarized")
    call.summary = summary
    if sentiment:
        call.sentiment = sentiment[:16]
    call.flags = {**(call.flags or {}), "summarized": True, "summary_meta": meta}
    await db.flush()
    if first:
        await emit(db, tenant_id, EventType.CALL_SUMMARIZED, {"call_id": str(call.id)})
    return first


async def recipients(db: AsyncSession, roles: list[str], at: datetime) -> list[Recipient]:
    out: list[Recipient] = []
    seen: set[tuple[str | None, str | None]] = set()
    users = (await db.scalars(select(User))).all()
    for role in roles:
        if role in ("owner", "office"):
            for u in users:
                if u.role == role:
                    out.append(Recipient(role, u.name, u.email, u.phone, u.locale or "en"))
        elif role == "oncall":
            for t in await people.current_oncall(db, at):
                linked = next((u for u in users if u.id == t.user_id), None)
                out.append(
                    Recipient(
                        "oncall",
                        t.name,
                        linked.email if linked else None,
                        t.phone,
                        linked.locale if linked else "en",
                    )
                )
    unique: list[Recipient] = []
    for r in out:
        key = (r.email, r.phone)
        if key not in seen:
            seen.add(key)
            unique.append(r)
    return unique


async def sms_number(db: AsyncSession) -> str | None:
    """The tenant's Retell number that may text customers (A2P approved), if any."""
    row = await db.scalar(
        select(PhoneNumber.e164).where(PhoneNumber.status == "active", PhoneNumber.a2p_status == "approved")
    )
    return row


async def claim(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    dedupe_key: str,
    channel: str,
    to: str,
    template: str,
    call_id: uuid.UUID | None = None,
    due_at: datetime | None = None,
    payload: dict[str, Any] | None = None,
) -> Notification | None:
    """Reserve one send. None = already sent/skipped (a retry): don't send again."""
    n = await db.scalar(select(Notification).where(Notification.dedupe_key == dedupe_key))
    if n is not None:
        return None if n.status in ("sent", "skipped", "cancelled") else n
    n = Notification(
        tenant_id=tenant_id,
        dedupe_key=dedupe_key[:200],
        channel=channel,
        to=to,
        template=template,
        status="scheduled" if due_at else "queued",
        due_at=due_at,
        call_id=call_id,
        payload=payload or {},
    )
    db.add(n)
    await db.flush()
    return n


async def notification(db: AsyncSession, notification_id: uuid.UUID) -> Notification | None:
    return await db.get(Notification, notification_id)


def mark(
    n: Notification, status: str, *, at: datetime, ref: str | None = None, error: str | None = None
) -> None:
    n.status = status
    n.provider_ref = ref
    n.error = error[:500] if error else None
    if status == "sent":
        n.sent_at = at


async def contact_for_job(db: AsyncSession, job_id: uuid.UUID) -> tuple[Job | None, Contact | None]:
    job = await db.get(Job, job_id)
    contact = await db.get(Contact, job.contact_id) if job and job.contact_id else None
    return job, contact


async def call_for_conversation(db: AsyncSession, conversation_id: uuid.UUID | None) -> Call | None:
    if conversation_id is None:
        return None
    return await db.scalar(select(Call).where(Call.conversation_id == conversation_id))


async def get_callback(db: AsyncSession, callback_id: uuid.UUID) -> Callback | None:
    return await db.get(Callback, callback_id)


# --- costs ----------------------------------------------------------------------------------------


async def record_cost(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    component: str,
    quantity: float,
    unit: str,
    cost_micros: int,
    at: datetime,
    call_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    meta: dict[str, Any] | None = None,
) -> None:
    db.add(
        UsageCost(
            tenant_id=tenant_id,
            occurred_at=at,
            call_id=call_id,
            conversation_id=conversation_id,
            component=component,
            quantity=quantity,
            unit=unit,
            cost_micros=cost_micros,
            meta=meta or {},
        )
    )
    await db.flush()


async def has_cost(db: AsyncSession, call_id: uuid.UUID, component: str) -> bool:
    n = await db.scalar(
        select(func.count())
        .select_from(UsageCost)
        .where(UsageCost.call_id == call_id, UsageCost.component == component)
    )
    return bool(n)


async def link_conversation_costs(db: AsyncSession, call: Call) -> None:
    """LLM turns are costed per conversation while the call runs; attach them to the call."""
    if call.conversation_id is None:
        return
    await db.execute(
        update(UsageCost)
        .where(UsageCost.conversation_id == call.conversation_id, UsageCost.call_id.is_(None))
        .values(call_id=call.id)
    )


async def recompute_call_cost(db: AsyncSession, call_id: uuid.UUID) -> int:
    total = int(
        await db.scalar(
            select(func.coalesce(func.sum(UsageCost.cost_micros), 0)).where(UsageCost.call_id == call_id)
        )
        or 0
    )
    call = await db.get(Call, call_id)
    if call is not None:
        call.cost_cents = round(total / 10_000)
        await db.flush()
    return total


async def call_costs(db: AsyncSession, call_id: uuid.UUID) -> dict[str, int]:
    rows = await db.execute(
        select(UsageCost.component, func.sum(UsageCost.cost_micros))
        .where(UsageCost.call_id == call_id)
        .group_by(UsageCost.component)
    )
    return {c: int(v or 0) for c, v in rows.all()}
