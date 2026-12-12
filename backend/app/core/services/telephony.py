"""Calls, transfers, numbers and Retell agent records (BUILD_SPEC 5.3, 9). The voice channel's core API.

Tenant resolution for an inbound number happens before any tenant is known. It uses one narrow RLS
policy (`number_lookup` on phone_numbers, migration 0003): a transaction that sets `app.lookup_e164`
can read the phone_numbers row for exactly that number and nothing else. No BYPASSRLS role is involved.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.db.session import platform_session
from app.core.events.outbox import emit
from app.core.events.types import EventType
from app.core.models import Call, Callback, Conversation, PhoneNumber, RetellAgent, Tenant, Transfer
from app.core.services import contacts as contact_svc
from app.core.services import work
from app.core.services.contacts import normalize_phone

# paused|suspended|offboarded tenants still get answered, by a message-taking agent (spec 2.3).
ANSWERING_STATUSES = frozenset({"onboarding", "live"})


@dataclass(frozen=True)
class NumberRoute:
    tenant_id: uuid.UUID
    e164: str
    status: str
    fallback_agent_id: str | None


async def resolve_number(e164: str, engine: AsyncEngine | None = None) -> NumberRoute | None:
    """Which tenant owns this Retell number? Platform-level read through the `number_lookup` policy."""
    number = normalize_phone(e164)
    async with platform_session(engine) as db:
        await db.execute(text("SELECT set_config('app.lookup_e164', :n, true)"), {"n": number})
        row = (
            await db.execute(
                select(
                    PhoneNumber.tenant_id, PhoneNumber.e164, PhoneNumber.status, PhoneNumber.fallback_agent_id
                ).where(PhoneNumber.e164 == number, PhoneNumber.status != "released")
            )
        ).first()
    if row is None:
        return None
    return NumberRoute(row[0], row[1], row[2], row[3])


async def voice_agent(db: AsyncSession) -> RetellAgent | None:
    """The tenant's Custom LLM agent (one multilingual agent, or the first language agent)."""
    rows = (await db.scalars(select(RetellAgent).where(RetellAgent.language != "fallback"))).all()
    synced = [r for r in rows if r.retell_agent_id]
    order = {"multi": 0, "en": 1, "es": 2}
    synced.sort(key=lambda r: order.get(r.language, 9))
    return synced[0] if synced else None


async def fallback_agent(db: AsyncSession) -> RetellAgent | None:
    return await db.scalar(select(RetellAgent).where(RetellAgent.language == "fallback"))


async def get_call(db: AsyncSession, provider_call_id: str) -> Call | None:
    return await db.scalar(select(Call).where(Call.provider_call_id == provider_call_id))


async def register_inbound_call(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    provider_call_id: str,
    from_e164: str | None,
    to_e164: str | None,
    config_version: str | None,
    now: datetime,
    direction: str = "inbound",
) -> tuple[Call, Conversation]:
    """Create (once) the call and its voice conversation. Retries of the inbound webhook return the same."""
    call = await get_call(db, provider_call_id)
    if call is not None and call.conversation_id is not None:
        conv = await db.get(Conversation, call.conversation_id)
        if conv is not None:
            return call, conv
    contact = await contact_svc.find_by_phone(db, from_e164) if from_e164 else None
    conv = await work.start_conversation(
        db, tenant_id, "voice", contact.id if contact else None, config_version
    )
    conv.started_at = now
    conv.last_activity_at = now
    call, _ = await work.upsert_call(
        db,
        tenant_id,
        {
            "provider_call_id": provider_call_id,
            "direction": direction,
            "from_e164": normalize_phone(from_e164) if from_e164 else None,
            "to_e164": normalize_phone(to_e164) if to_e164 else None,
            "conversation_id": conv.id,
            "contact_id": contact.id if contact else None,
            "config_version": config_version,
        },
    )
    return call, conv


async def ensure_call(
    db: AsyncSession, tenant_id: uuid.UUID, provider_call_id: str, data: dict[str, Any]
) -> Call:
    call = await get_call(db, provider_call_id)
    if call is None:
        call, _ = await work.upsert_call(
            db, tenant_id, {"provider_call_id": provider_call_id, "direction": "inbound", **data}
        )
    return call


async def call_started(
    db: AsyncSession, tenant_id: uuid.UUID, provider_call_id: str, data: dict[str, Any], at: datetime | None
) -> Call:
    call = await ensure_call(db, tenant_id, provider_call_id, data)
    if call.started_at is None:
        call.started_at = at
    await db.flush()
    return call


async def request_transfer(
    db: AsyncSession, tenant_id: uuid.UUID, provider_call_id: str, target_e164: str, now: datetime
) -> Transfer:
    """The agent asked Retell to transfer. Recorded before Retell confirms, so a dropped call still alerts."""
    call = await ensure_call(db, tenant_id, provider_call_id, {})
    attempt = len((await db.scalars(select(Transfer).where(Transfer.call_id == call.id))).all()) + 1
    t = Transfer(
        tenant_id=tenant_id,
        call_id=call.id,
        target_e164=normalize_phone(target_e164),
        attempt=attempt,
        status="requested",
        started_at=now,
    )
    db.add(t)
    await db.flush()
    return t


async def transfer_event(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    provider_call_id: str,
    event: str,
    target: str | None,
    at: datetime,
) -> Transfer | None:
    """transfer_started|bridged|cancelled|ended -> the latest transfer row to that number."""
    call = await ensure_call(db, tenant_id, provider_call_id, {})
    q = select(Transfer).where(Transfer.call_id == call.id).order_by(Transfer.attempt.desc())
    rows = list((await db.scalars(q)).all())
    number = normalize_phone(target) if target else None
    t = next((r for r in rows if number is None or r.target_e164 == number), None)
    if t is None:
        if number is None:
            return None
        t = Transfer(
            tenant_id=tenant_id,
            call_id=call.id,
            target_e164=number,
            attempt=len(rows) + 1,
            status="requested",
            started_at=at,
        )
        db.add(t)
    if event == "transfer_started":
        t.status = "ringing"
    elif event == "transfer_bridged":
        t.status = "bridged"
    elif event == "transfer_cancelled":
        t.status = "no_answer"
        t.ended_at = at
    elif event == "transfer_ended":
        if t.status != "bridged":
            t.status = "no_answer"
        t.ended_at = at
    await db.flush()
    return t


async def call_ended(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    provider_call_id: str,
    data: dict[str, Any],
    now: datetime,
) -> Call:
    """Store the end of a call (emits call.completed once). A transfer that never bridged is an emergency
    the caller didn't get through on: make sure an urgent callback exists and emit transfer.failed."""
    call = await ensure_call(db, tenant_id, provider_call_id, {})
    patch = {k: v for k, v in data.items() if v is not None}
    flags = {**(call.flags or {}), **patch.pop("flags", {})}
    transfers = list((await db.scalars(select(Transfer).where(Transfer.call_id == call.id))).all())
    if transfers and not any(t.status == "bridged" for t in transfers):
        for t in transfers:
            if t.status in ("requested", "ringing"):
                t.status = "no_answer"
                t.ended_at = t.ended_at or now
        if not flags.get("transfer_failed_handled"):
            await _transfer_failed(db, tenant_id, call, now)
            flags["transfer_failed_handled"] = True
        patch.setdefault("outcome", "transfer_failed")
    elif any(t.status == "bridged" for t in transfers):
        patch.setdefault("outcome", "transferred")
    patch["flags"] = flags
    return await work.update_call(db, tenant_id, call.id, patch)


async def call_analyzed(
    db: AsyncSession, tenant_id: uuid.UUID, provider_call_id: str, analysis: dict[str, Any]
) -> Call:
    call = await ensure_call(db, tenant_id, provider_call_id, {})
    call.flags = {**(call.flags or {}), "retell_analysis": analysis}
    if analysis.get("user_sentiment"):
        call.sentiment = str(analysis["user_sentiment"]).lower()[:16]
    await db.flush()
    await emit(db, tenant_id, EventType.CALL_ANALYZED, {"call_id": str(call.id)})
    return call


async def _transfer_failed(db: AsyncSession, tenant_id: uuid.UUID, call: Call, now: datetime) -> None:
    existing = None
    if call.conversation_id is not None:
        existing = await db.scalar(
            select(Callback).where(
                Callback.conversation_id == call.conversation_id, Callback.urgency.in_(("safety", "urgent"))
            )
        )
    if existing is None and call.from_e164:
        await work.create_callback(
            db,
            tenant_id,
            phone=call.from_e164,
            reason="URGENT: live transfer did not connect",
            urgency="urgent",
            due_at=now,
            conversation_id=call.conversation_id,
            language=call.language,
        )
    await emit(
        db,
        tenant_id,
        EventType.TRANSFER_FAILED,
        {"call_id": str(call.id), "conversation_id": str(call.conversation_id or "")},
    )


async def mark_transfer_failed_handled(db: AsyncSession, provider_call_id: str) -> None:
    """The live agent already took an urgent callback after a failed transfer; don't do it twice."""
    call = await get_call(db, provider_call_id)
    if call is not None:
        call.flags = {**(call.flags or {}), "transfer_failed_handled": True}
        await db.flush()


async def save_call_metrics(db: AsyncSession, provider_call_id: str, patch: dict[str, Any]) -> None:
    call = await get_call(db, provider_call_id)
    if call is None:
        return
    for k, v in patch.items():
        if v is not None:
            setattr(call, k, v)
    await db.flush()


async def known_call_ids(db: AsyncSession, ids: list[str]) -> set[str]:
    if not ids:
        return set()
    rows = await db.scalars(select(Call.provider_call_id).where(Call.provider_call_id.in_(ids)))
    return set(rows.all())


async def record_reconciled_call(
    db: AsyncSession, tenant_id: uuid.UUID, retell_call: dict[str, Any], now: datetime
) -> Call:
    """A call Retell handled while we were down (fallback agent). Stored like any call, flagged reconciled,
    so the post-call pipeline summarizes it and the owner still gets the message."""
    started = _ms(retell_call.get("start_timestamp")) or now
    _, conv = await register_inbound_call(
        db,
        tenant_id,
        provider_call_id=retell_call["call_id"],
        from_e164=retell_call.get("from_number"),
        to_e164=retell_call.get("to_number"),
        config_version=None,
        now=started,
        direction=retell_call.get("direction") or "inbound",
    )
    for i, u in enumerate(retell_call.get("transcript_object") or []):
        role = "caller" if u.get("role") == "user" else "agent"
        await work.add_interaction(
            db,
            tenant_id,
            conv.id,
            direction="inbound" if role == "caller" else "outbound",
            content={
                "type": "turn",
                "role": role,
                "text": u.get("content", ""),
                "meta": {"reconciled": True},
            },
            occurred_at=started.replace(microsecond=0) + _us(i),
        )
    conv.status = "closed"
    ended = _ms(retell_call.get("end_timestamp")) or now
    return await call_ended(
        db,
        tenant_id,
        retell_call["call_id"],
        {
            "started_at": started,
            "ended_at": ended,
            "duration_s": int((retell_call.get("duration_ms") or 0) / 1000) or None,
            "disconnect_reason": retell_call.get("disconnection_reason"),
            "transcript": retell_call.get("transcript_object") or [],
            "outcome": "voicemail",
            "flags": {"reconciled": True, "handled_by": "fallback_agent"},
        },
        now,
    )


async def upsert_retell_agent(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    language: str,
    retell_agent_id: str,
    voice_id: str | None,
    config_version: str | None,
    now: datetime,
    retell_llm_id: str | None = None,
) -> RetellAgent:
    row = await db.scalar(select(RetellAgent).where(RetellAgent.language == language))
    if row is None:
        row = RetellAgent(tenant_id=tenant_id, language=language)
        db.add(row)
    row.retell_agent_id = retell_agent_id
    row.voice_id = voice_id
    row.retell_llm_id = retell_llm_id
    row.config_version = config_version
    row.last_synced_at = now
    await db.flush()
    return row


async def forget_retell_agents(db: AsyncSession) -> None:
    """Drop local agent records (after the contract check deleted them in Retell)."""
    for row in (await db.scalars(select(RetellAgent))).all():
        await db.delete(row)
    await db.flush()


async def numbers(db: AsyncSession) -> list[PhoneNumber]:
    return list((await db.scalars(select(PhoneNumber).order_by(PhoneNumber.e164))).all())


async def upsert_number(
    db: AsyncSession, tenant_id: uuid.UUID, e164: str, patch: dict[str, Any]
) -> PhoneNumber:
    number = normalize_phone(e164)
    row = await db.scalar(select(PhoneNumber).where(PhoneNumber.e164 == number))
    if row is None:
        row = PhoneNumber(tenant_id=tenant_id, e164=number, provider="retell")
        db.add(row)
    for k, v in patch.items():
        setattr(row, k, v)
    await db.flush()
    return row


async def tenant(db: AsyncSession, tenant_id: uuid.UUID) -> Tenant | None:
    return await db.get(Tenant, tenant_id)


def _ms(value: int | None) -> datetime | None:
    return datetime.fromtimestamp(value / 1000, UTC) if value else None


def _us(n: int) -> timedelta:
    return timedelta(microseconds=n)
