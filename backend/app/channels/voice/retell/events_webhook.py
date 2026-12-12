"""Retell lifecycle webhooks (BUILD_SPEC 9.3, 9.4): call_started, call_ended, call_analyzed, transfer_*.

The signature is checked by the router over the raw body. Work here is a few row updates in one tenant
transaction; anything heavy (summaries, notifications, CRM) happens in workers via the outbox events
these updates emit (`call.completed`, `transfer.failed`). Handlers are idempotent, and a receipt keyed on
event + call_id (+ transfer target and time) skips retries we already processed.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from app.channels.voice.retell import protocol as p
from app.channels.voice.retell.llm_ws import VoiceDeps
from app.core.db.session import tenant_session
from app.core.services import telephony, webhooks
from app.observability.logging import bind_context, get_logger

log = get_logger(__name__)

PROVIDER = "retell"


async def resolve_tenant(deps: VoiceDeps, call: p.RetellCall) -> uuid.UUID | None:
    meta = call.metadata or {}
    if meta.get("tenant_id"):
        try:
            return uuid.UUID(str(meta["tenant_id"]))
        except ValueError:
            pass
    ours = call.to_number if call.direction != "outbound" else call.from_number
    if not ours:
        return None
    route = await telephony.resolve_number(ours, deps.engine)
    return route.tenant_id if route else None


async def handle_event(deps: VoiceDeps, ev: p.CallEvent) -> str:
    """Returns what happened: processed | duplicate | ignored | unknown_tenant."""
    bind_context(call_id=ev.call.call_id)
    key = ev.idempotency_key()
    if await webhooks.seen(PROVIDER, key, deps.engine):
        return "duplicate"
    if ev.event == "transcript_updated":
        return "ignored"
    if (ev.call.metadata or {}).get("purpose") == "verify_phone":
        # Phone-verification calls are not customer calls: no call record, summary or billing minutes.
        await webhooks.record(PROVIDER, key, "ignored", deps.engine)
        return "ignored"
    tid = await resolve_tenant(deps, ev.call)
    if tid is None:
        log.warning("voice.event_unknown_tenant", retell_event=ev.event)
        await webhooks.record(PROVIDER, key, "unknown_tenant", deps.engine)
        return "unknown_tenant"
    bind_context(tenant_id=str(tid))
    now = deps.now()
    ended_conversation: str | None = None
    async with tenant_session(tid, deps.engine) as db:
        c = ev.call
        base = {
            "from_e164": c.from_number,
            "to_e164": c.to_number,
            "direction": c.direction or "inbound",
        }
        if ev.event == "call_started":
            await telephony.call_started(db, tid, c.call_id, base, _ts(c.start_timestamp) or now)
        elif ev.event == "call_ended":
            data: dict[str, Any] = {
                "started_at": _ts(c.start_timestamp),
                "ended_at": _ts(c.end_timestamp) or now,
                "duration_s": int(c.duration_ms / 1000) if c.duration_ms else _duration(c),
                "disconnect_reason": (c.disconnection_reason or "")[:64] or None,
                "transcript": c.transcript_object or None,
            }
            flags: dict[str, Any] = {}
            if (c.metadata or {}).get("mode") == "fallback":
                flags["handled_by"] = "fallback_agent"
            if c.recording_url:
                flags["recording_url"] = c.recording_url
            if c.call_cost:
                flags["retell_cost"] = c.call_cost
            if flags:
                data["flags"] = flags
            await telephony.ensure_call(db, tid, c.call_id, base)
            await telephony.call_ended(db, tid, c.call_id, data, now)
            row = await telephony.get_call(db, c.call_id)
            ended_conversation = str(row.conversation_id) if row and row.conversation_id else None
        elif ev.event == "call_analyzed":
            await telephony.ensure_call(db, tid, c.call_id, base)
            await telephony.call_analyzed(db, tid, c.call_id, c.call_analysis or {})
        elif ev.event.startswith("transfer_"):
            dest = ev.transfer_destination
            number = dest.get("number") if isinstance(dest, dict) else dest
            await telephony.transfer_event(db, tid, c.call_id, ev.event, number, now)
    if ev.event == "call_ended" and ended_conversation:
        await _follow_up_hang_up(deps, tid, c.call_id, ended_conversation)
    await webhooks.record(PROVIDER, key, "processed", deps.engine)
    log.info("voice.event", retell_event=ev.event)
    return "processed"


async def _follow_up_hang_up(deps: VoiceDeps, tid: uuid.UUID, call_id: str, conversation_id: str) -> None:
    """The call is over (Retell says so). If the agent never finished, the caller hung up mid-way."""
    try:
        out = await deps.runtime.caller_hung_up(conversation_id)
    except Exception:  # the call record is already saved; never fail the webhook over this
        log.exception("voice.hangup_followup_failed")
        return
    if out:
        async with tenant_session(tid, deps.engine) as db:
            await telephony.save_call_metrics(
                db, call_id, {"outcome": out if out == "callback" else "abandoned"}
            )
        log.info("voice.caller_hung_up", outcome=out)


def _ts(ms: int | None) -> datetime | None:
    return datetime.fromtimestamp(ms / 1000, UTC) if ms else None


def _duration(c: p.RetellCall) -> int | None:
    if c.start_timestamp and c.end_timestamp:
        return int((c.end_timestamp - c.start_timestamp) / 1000)
    return None
