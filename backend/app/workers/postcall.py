"""Post-call pipeline (BUILD_SPEC 11, phase 5): summarizer, notifier, usage_meter, recordings, reminders.

    call.completed ──► summarizer ──► call.summarized ──► notifier (owner/office/on-call: email + SMS)
                   ├─► usage_meter (Retell minutes, LLM tokens → usage_costs, calls.cost_cents)
                   └─► recordings (Retell recording → S3)
    transfer.failed / urgent callback.created ──► notifier (urgent SMS + email, once per emergency)
    booking.created ──► notifier (customer confirmation; 24 h and 2 h reminders scheduled)
    reminders sweep ──► due reminders sent (or cancelled if the booking moved)

Every send goes through a `notifications` row keyed by a dedupe key, written before the provider call, so
retries never double-text anyone. Handlers are idempotent; `processed_messages` skips finished messages.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.llm.costs import cost_micros
from app.agent.llm.types import LLMClient
from app.agent.summary import summarize
from app.core.db.session import admin_engine, tenant_session
from app.core.models import Notification
from app.core.services import postcall, telephony
from app.core.services import tenants as tenant_svc
from app.core.services.scheduling import window_label
from app.integrations.messaging.base import (
    Email,
    EmailSender,
    MessagingError,
    NotConfigured,
    Sms,
    SmsSender,
    segments,
)
from app.integrations.storage.blobs import BlobStore, build_blob_store
from app.observability.logging import bind_context, get_logger
from app.settings import Settings
from app.workers import messages as tpl
from app.workers.idempotency import once
from app.workers.queue import Message
from app.workers.runtime import handler

log = get_logger(__name__)

PRICES_FILE = Path(__file__).resolve().parents[2] / "config" / "unit_prices.yaml"
REMINDER_HOURS = (24, 2)


@lru_cache
def unit_prices() -> dict[str, int]:
    data: dict[str, int] = yaml.safe_load(PRICES_FILE.read_text())
    return data


@dataclass
class PostCallDeps:
    settings: Settings
    email: EmailSender
    staff_sms: SmsSender
    customer_sms: SmsSender
    blobs: BlobStore
    summary_llm: LLMClient | None = None
    engine: AsyncEngine | None = None  # app_user engine (RLS)
    admin_engine: AsyncEngine | None = None  # reminder sweep only: finds due rows across tenants
    http: httpx.AsyncClient = field(default_factory=lambda: httpx.AsyncClient(timeout=30.0))
    clock: Callable[[], datetime] | None = None

    def now(self) -> datetime:
        return self.clock() if self.clock else datetime.now(UTC)


# --- summarizer ------------------------------------------------------------------------------------


async def summarize_call(
    deps: PostCallDeps, tenant_id: uuid.UUID, call_id: uuid.UUID, *, only_if_missing: bool = False
) -> str | None:
    """Summarize once per call. `call.analyzed` arrives after `call.completed`; it only fills a gap (e.g. a
    reconciled call), so the model isn't paid twice for the same call."""
    async with tenant_session(tenant_id, deps.engine) as db:
        cfg = await tenant_svc.get_effective_config(db, tenant_id, None)
        brief = await postcall.call_brief(db, cfg, call_id)
    if brief is None or (only_if_missing and brief.get("summary")):
        return None
    s = await summarize(brief, deps.summary_llm)
    async with tenant_session(tenant_id, deps.engine) as db:
        await postcall.save_summary(
            db,
            tenant_id,
            call_id,
            summary=s.text,
            sentiment=s.sentiment,
            meta={"model": deps.summary_llm.model if deps.summary_llm else "template"},
        )
        for u in s.usage:
            micros, priced = cost_micros(u)
            await postcall.record_cost(
                db,
                tenant_id,
                component="llm",
                quantity=u.input_tokens + u.output_tokens,
                unit="tokens",
                cost_micros=micros,
                at=deps.now(),
                call_id=call_id,
                meta={"purpose": "summary", "model": u.model, "priced": priced},
            )
    return s.text


# --- notifier --------------------------------------------------------------------------------------


async def _deliver(
    deps: PostCallDeps,
    tenant_id: uuid.UUID,
    *,
    key: str,
    channel: str,
    to: str,
    template: str,
    msg: Email | Sms,
    call_id: uuid.UUID | None = None,
    customer: bool = False,
) -> str:
    """Claim → send → mark. Returns sent|duplicate|skipped. Provider errors re-raise (queue retries)."""
    async with tenant_session(tenant_id, deps.engine) as db:
        n = await postcall.claim(
            db, tenant_id, dedupe_key=key, channel=channel, to=to, template=template, call_id=call_id
        )
        if n is None:
            return "duplicate"
        nid = n.id
    status, ref, error = "sent", None, None
    try:
        if isinstance(msg, Email):
            ref = await deps.email.send(msg)
        else:
            ref = await (deps.customer_sms if customer else deps.staff_sms).send(msg)
    except NotConfigured as exc:
        status, error = "skipped", str(exc)
    except MessagingError as exc:
        status, error = "failed", str(exc)
    async with tenant_session(tenant_id, deps.engine) as db:
        row = await postcall.notification(db, nid)
        if row is not None:
            postcall.mark(row, status, at=deps.now(), ref=ref, error=error)
        if status == "sent":
            await _cost(deps, db, tenant_id, msg, call_id, customer)
    log.info("notify.delivered", channel=channel, template=template, status=status)
    if status == "failed":
        raise MessagingError(error or "send failed")
    return status


async def _cost(
    deps: PostCallDeps,
    db: Any,
    tenant_id: uuid.UUID,
    msg: Email | Sms,
    call_id: uuid.UUID | None,
    customer: bool,
) -> None:
    prices = unit_prices()
    if isinstance(msg, Email):
        component, qty, unit = "email", 1.0, "emails"
        micros = prices["postmark_per_email_micros"]
        provider = deps.email.name
    else:
        component, qty, unit = "sms", float(segments(msg.body)), "segments"
        provider = (deps.customer_sms if customer else deps.staff_sms).name
        per = prices["retell_sms_per_segment_micros" if customer else "aws_sms_per_segment_micros"]
        micros = int(qty * per)
    await postcall.record_cost(
        db,
        tenant_id,
        component=component,
        quantity=qty,
        unit=unit,
        cost_micros=micros,
        at=deps.now(),
        call_id=call_id,
        meta={"provider": provider, "audience": "customer" if customer else "staff"},
    )


async def notify_call_summary(deps: PostCallDeps, tenant_id: uuid.UUID, call_id: uuid.UUID) -> list[str]:
    async with tenant_session(tenant_id, deps.engine) as db:
        cfg = await tenant_svc.get_effective_config(db, tenant_id, None)
        brief = await postcall.call_brief(db, cfg, call_id)
        policy = cfg.policies.notify_policy
        people = await postcall.recipients(db, list(policy.recipients), deps.now())
    if brief is None or not brief.get("summary"):
        return []
    out: list[str] = []
    summary = brief["summary"]
    for r in people:
        if "email" in policy.call_summary and r.email:
            msg = tpl.summary_email(brief, summary, r.email, deps.settings.PUBLIC_WEB_URL)
            out.append(
                await _deliver(
                    deps,
                    tenant_id,
                    key=f"summary:{call_id}:email:{r.email}",
                    channel="email",
                    to=r.email,
                    template="call_summary",
                    msg=msg,
                    call_id=call_id,
                )
            )
        if "sms" in policy.call_summary and r.phone:
            sms = Sms(to=r.phone, body=tpl.summary_sms(brief, summary))
            out.append(
                await _deliver(
                    deps,
                    tenant_id,
                    key=f"summary:{call_id}:sms:{r.phone}",
                    channel="sms",
                    to=r.phone,
                    template="call_summary",
                    msg=sms,
                    call_id=call_id,
                )
            )
    return out


async def notify_urgent(
    deps: PostCallDeps,
    tenant_id: uuid.UUID,
    *,
    emergency_key: str,
    who: str,
    phone: str | None,
    reason: str,
    call_id: uuid.UUID | None,
) -> list[str]:
    """One alert per emergency per recipient and channel, however many events report it."""
    async with tenant_session(tenant_id, deps.engine) as db:
        cfg = await tenant_svc.get_effective_config(db, tenant_id, None)
        policy = cfg.policies.notify_policy
        people = await postcall.recipients(db, list(policy.recipients), deps.now())
    out: list[str] = []
    for r in people:
        lang = r.lang if r.lang in ("en", "es") else "en"
        if "sms" in policy.urgent and r.phone:
            body = tpl.urgent_text(lang, cfg.company_name, who, phone, reason)
            out.append(
                await _deliver(
                    deps,
                    tenant_id,
                    key=f"urgent:{emergency_key}:sms:{r.phone}",
                    channel="sms",
                    to=r.phone,
                    template="urgent",
                    msg=Sms(to=r.phone, body=body),
                    call_id=call_id,
                )
            )
        if "email" in policy.urgent and r.email:
            out.append(
                await _urgent_email(deps, tenant_id, cfg, r, emergency_key, who, phone, reason, call_id)
            )
    if "email" not in policy.urgent and not any(s in ("sent", "duplicate") for s in out):
        # No configured channel reached anyone (no staff phone, or staff SMS not set up yet):
        # an emergency must still reach a human, so fall back to email.
        for r in people:
            if r.email:
                out.append(
                    await _urgent_email(deps, tenant_id, cfg, r, emergency_key, who, phone, reason, call_id)
                )
        if out:
            log.warning("notify.urgent_email_fallback", sent=out.count("sent"))
    if not any(s in ("sent", "duplicate") for s in out):
        log.error("notify.urgent_no_recipient")  # never silently: surfaces in alerts
    return out


async def _urgent_email(
    deps: PostCallDeps,
    tenant_id: uuid.UUID,
    cfg: Any,
    r: Any,
    emergency_key: str,
    who: str,
    phone: str | None,
    reason: str,
    call_id: uuid.UUID | None,
) -> str:
    lang = r.lang if r.lang in ("en", "es") else "en"
    msg = tpl.urgent_email(lang, cfg.company_name, who, phone, reason, r.email)
    return await _deliver(
        deps,
        tenant_id,
        key=f"urgent:{emergency_key}:email:{r.email}",
        channel="email",
        to=r.email,
        template="urgent",
        msg=msg,
        call_id=call_id,
    )


async def notify_transfer_failed(
    deps: PostCallDeps, tenant_id: uuid.UUID, payload: dict[str, Any]
) -> list[str]:
    call_id = uuid.UUID(payload["call_id"])
    async with tenant_session(tenant_id, deps.engine) as db:
        cfg = await tenant_svc.get_effective_config(db, tenant_id, None)
        brief = await postcall.call_brief(db, cfg, call_id)
    if brief is None:
        return []
    key = payload.get("conversation_id") or str(call_id)
    who = brief.get("caller_name") or ("cliente" if brief["lang"] == "es" else "caller")
    reason = "Live transfer did not connect." if brief["lang"] != "es" else "La transferencia no conectó."
    return await notify_urgent(
        deps,
        tenant_id,
        emergency_key=key,
        who=who,
        phone=brief.get("caller_phone"),
        reason=reason,
        call_id=call_id,
    )


async def notify_callback(deps: PostCallDeps, tenant_id: uuid.UUID, payload: dict[str, Any]) -> list[str]:
    if payload.get("urgency") not in ("safety", "urgent"):
        return []  # routine callbacks are in the call summary
    async with tenant_session(tenant_id, deps.engine) as db:
        cb = await postcall.get_callback(db, uuid.UUID(payload["callback_id"]))
        if cb is None:
            return []
        call = await postcall.call_for_conversation(db, cb.conversation_id)
        from app.core.models import Contact

        contact = await db.get(Contact, cb.contact_id) if cb.contact_id else None
        key = str(cb.conversation_id or cb.id)
        who = (contact.name if contact else None) or "caller"
        phone = next(iter(contact.phones or []), None) if contact else None
        reason, call_id = cb.reason, call.id if call else None
    return await notify_urgent(
        deps, tenant_id, emergency_key=key, who=who, phone=phone, reason=reason, call_id=call_id
    )


async def notify_booking(deps: PostCallDeps, tenant_id: uuid.UUID, payload: dict[str, Any]) -> list[str]:
    """Customer confirmation now + reminders 24 h and 2 h before (SMS if the number can text, else email)."""
    job_id = uuid.UUID(payload["job_id"])
    now = deps.now()
    async with tenant_session(tenant_id, deps.engine) as db:
        cfg = await tenant_svc.get_effective_config(db, tenant_id, None)
        job, contact = await postcall.contact_for_job(db, job_id)
        from_number = await postcall.sms_number(db)
        if job is None or contact is None or job.window_start is None or job.window_end is None:
            return []
        lang = contact.language if contact.language in ("en", "es") else cfg.languages[0]
        tz = ZoneInfo(cfg.timezone)
        window = window_label(job.window_start, job.window_end, tz, lang)
        label = cfg.pack.job_type(job.job_type).label
        job_label = str(getattr(label, lang, label.en)).lower()
        address = (
            ", ".join(str(a[k]) for a in [job.address or {}] for k in ("line1", "city") if a.get(k)) or None
        )
        phone = next(iter(contact.phones or []), None)
        email = next(iter(contact.emails or []), None)
        can_sms = bool(from_number and phone and contact.sms_opt_out_at is None)
        start = job.window_start
        call = await postcall.call_for_conversation(db, job.source_conversation_id)
        call_id = call.id if call else None
        channel, to = ("sms", phone) if can_sms else ("email", email)
        if to:
            for hours in REMINDER_HOURS:
                due = start - timedelta(hours=hours)
                if due > now + timedelta(minutes=30):
                    await postcall.claim(
                        db,
                        tenant_id,
                        dedupe_key=f"remind{hours}:{job_id}:{start.isoformat()}",
                        channel=channel,
                        to=to,
                        template=f"reminder_{hours}h",
                        due_at=due,
                        call_id=call_id,
                        payload={
                            "job_id": str(job_id),
                            "window_start": start.isoformat(),
                            "hours": hours,
                            "lang": lang,
                            "from_number": from_number,
                        },
                    )
    if not to:
        return ["skipped"]
    body = tpl.booking_confirmation(lang, cfg.company_name, job_label, window, address)
    msg: Email | Sms
    if channel == "sms":
        msg = Sms(to=to, body=body, from_number=from_number, metadata={"job_id": str(job_id)})
    else:
        msg = tpl.customer_email(lang, cfg.company_name, body, to, "booking-confirmation")
    return [
        await _deliver(
            deps,
            tenant_id,
            key=f"confirm:{job_id}:{start.isoformat()}",
            channel=channel,
            to=to,
            template="booking_confirmation",
            msg=msg,
            call_id=call_id,
            customer=True,
        )
    ]


# --- reminders --------------------------------------------------------------------------------------


async def send_due_reminders(deps: PostCallDeps, limit: int = 200) -> int:
    """Sweep: send reminders whose time has come; cancel those whose booking moved or was cancelled.
    Finding due rows reads across tenants (admin engine, notifications only, like the outbox relay);
    each send then runs in its tenant's RLS session."""
    now = deps.now()
    async with tenant_session_admin(deps) as db:
        due = (
            await db.execute(
                select(Notification.id, Notification.tenant_id)
                .where(Notification.status == "scheduled", Notification.due_at <= now)
                .order_by(Notification.due_at)
                .limit(limit)
            )
        ).all()
    sent = 0
    for nid, tid in due:
        sent += await _send_reminder(deps, tid, nid, now)
    return sent


def tenant_session_admin(deps: PostCallDeps) -> Any:
    from app.core.db.session import admin_session

    return admin_session(deps.admin_engine or admin_engine())


async def _send_reminder(deps: PostCallDeps, tenant_id: uuid.UUID, nid: uuid.UUID, now: datetime) -> int:
    async with tenant_session(tenant_id, deps.engine) as db:
        n = await postcall.notification(db, nid)
        if n is None or n.status != "scheduled":
            return 0
        p = n.payload or {}
        job, _ = await postcall.contact_for_job(db, uuid.UUID(p["job_id"]))
        moved = (
            job is None
            or job.status == "cancelled"
            or job.window_start is None
            or (job.window_start.isoformat() != p["window_start"])
        )
        if moved or job is None or job.window_start is None or job.window_end is None:
            postcall.mark(n, "cancelled", at=now)
            return 0
        cfg = await tenant_svc.get_effective_config(db, tenant_id, None)
        lang = p.get("lang", "en")
        label = cfg.pack.job_type(job.job_type).label
        window = window_label(job.window_start, job.window_end, ZoneInfo(cfg.timezone), lang)
        body = tpl.booking_reminder(
            lang, cfg.company_name, str(getattr(label, lang, label.en)).lower(), window, int(p["hours"])
        )
        n.status = "queued"
        channel, to, call_id = n.channel, n.to, n.call_id
    msg: Email | Sms
    if channel == "sms":
        msg = Sms(to=to, body=body, from_number=p.get("from_number"))
    else:
        msg = tpl.customer_email(lang, cfg.company_name, body, to, "booking-reminder")
    # The row exists (claimed at booking time); _deliver re-claims it by key and sends once.
    async with tenant_session(tenant_id, deps.engine) as db:
        row = await postcall.notification(db, nid)
        key = row.dedupe_key if row else None
    if key is None:
        return 0
    status = await _deliver(
        deps,
        tenant_id,
        key=key,
        channel=channel,
        to=to,
        template=f"reminder_{p['hours']}h",
        msg=msg,
        call_id=call_id,
        customer=True,
    )
    return 1 if status == "sent" else 0


# --- usage meter + recordings -------------------------------------------------------------------------


async def meter_call(deps: PostCallDeps, tenant_id: uuid.UUID, call_id: uuid.UUID) -> dict[str, int]:
    """Cost rows per component for one call (spec 5.5 usage_costs) and the total on the call."""
    prices = unit_prices()
    async with tenant_session(tenant_id, deps.engine) as db:
        from app.core.models import Call

        call = await db.get(Call, call_id)
        if call is None:
            return {}
        await postcall.link_conversation_costs(db, call)
        if not await postcall.has_cost(db, call_id, "retell"):
            retell_cost = (call.flags or {}).get("retell_cost") or {}
            minutes = round((call.duration_s or 0) / 60, 2)
            if retell_cost.get("combined_cost") is not None:
                micros, source = int(float(retell_cost["combined_cost"]) * 10_000), "retell_call_cost"
            else:
                micros, source = int(minutes * prices["retell_voice_per_minute_micros"]), "estimate"
            await postcall.record_cost(
                db,
                tenant_id,
                component="retell",
                quantity=minutes,
                unit="minutes",
                cost_micros=micros,
                at=deps.now(),
                call_id=call_id,
                conversation_id=call.conversation_id,
                meta={"source": source},
            )
        await postcall.recompute_call_cost(db, call_id)
        return await postcall.call_costs(db, call_id)


async def store_recording(deps: PostCallDeps, tenant_id: uuid.UUID, call_id: uuid.UUID) -> str | None:
    async with tenant_session(tenant_id, deps.engine) as db:
        from app.core.models import Call

        cfg = await tenant_svc.get_effective_config(db, tenant_id, None)
        call = await db.get(Call, call_id)
        if call is None or call.recording_s3_key or not cfg.policies.recording_policy.record:
            return call.recording_s3_key if call else None
        url = (call.flags or {}).get("recording_url")
        provider_call_id = call.provider_call_id
    if not url:
        return None
    r = await deps.http.get(url)
    r.raise_for_status()
    key = f"tenants/{tenant_id}/recordings/{call_id}.wav"  # per-tenant prefix (spec 17)
    await deps.blobs.put(key, r.content, r.headers.get("content-type", "audio/wav"))
    async with tenant_session(tenant_id, deps.engine) as db:
        await telephony.save_call_metrics(db, provider_call_id, {"recording_s3_key": key})
    return key


# --- queue handlers -----------------------------------------------------------------------------------


def build_postcall_deps(settings: Settings) -> PostCallDeps:
    from app.agent.factory import provider
    from app.integrations.messaging.email_senders import PostmarkEmail, SesEmail, SmtpEmail
    from app.integrations.messaging.sms_senders import AwsSms, NoSms, RetellSms

    email: EmailSender
    blobs: BlobStore
    staff: SmsSender
    customer: SmsSender
    backend = settings.EMAIL_BACKEND or ("fake" if settings.USE_FAKES else "ses")
    if backend == "fake":
        from app.integrations.fakes.messaging import FakeEmail

        email = FakeEmail()
    elif backend == "smtp":
        email = SmtpEmail(settings.SMTP_URL, settings.EMAIL_FROM)
    elif backend == "ses":
        email = SesEmail(
            settings.EMAIL_FROM,
            settings.AWS_REGION,
            settings.AWS_ENDPOINT_URL,
            settings.SES_CONFIGURATION_SET,
        )
    else:
        if settings.POSTMARK_SERVER_TOKEN is None:
            raise RuntimeError("EMAIL_BACKEND=postmark needs POSTMARK_SERVER_TOKEN")
        email = PostmarkEmail(settings.POSTMARK_SERVER_TOKEN.get_secret_value(), settings.EMAIL_FROM)
    if settings.USE_FAKES:
        from app.integrations.fakes.messaging import FakeSms

        staff, customer = FakeSms(), FakeSms(require_from=True)
    else:
        from app.channels.voice.retell.router import build_voice_deps

        retell = build_voice_deps(settings).retell
        provider_name = settings.STAFF_SMS_PROVIDER.value
        if provider_name == "aws":
            staff = AwsSms(
                settings.AWS_SMS_ORIGINATION_NUMBER, settings.AWS_REGION, settings.AWS_ENDPOINT_URL
            )
        elif provider_name == "retell":
            staff = RetellSms(retell, settings.RETELL_SMS_NOTIFY_AGENT_ID)
        else:
            staff = NoSms()
        customer = RetellSms(retell, settings.RETELL_SMS_NOTIFY_AGENT_ID)
    blobs = build_blob_store(settings)
    llm: LLMClient | None = None
    if provider(settings) == "anthropic" and settings.ANTHROPIC_API_KEY is not None:
        from app.agent.llm.anthropic_client import AnthropicLLM

        llm = AnthropicLLM(
            api_key=settings.ANTHROPIC_API_KEY.get_secret_value(),
            model=settings.LLM_ASYNC_MODEL,
            effort="low",
            thinking="adaptive",
            timeout_s=60,
        )
    return PostCallDeps(
        settings=settings, email=email, staff_sms=staff, customer_sms=customer, blobs=blobs, summary_llm=llm
    )


@lru_cache
def deps() -> PostCallDeps:
    from app.settings import get_settings

    return build_postcall_deps(get_settings())


def _ids(message: Message) -> tuple[uuid.UUID, dict[str, Any]]:
    body = message.body
    bind_context(tenant_id=body.get("tenant_id"), event=body.get("type"))
    return uuid.UUID(body["tenant_id"]), body.get("payload") or {}


async def handle_summarizer(d: PostCallDeps, message: Message) -> None:
    tid, payload = _ids(message)
    analyzed = message.body.get("type") == "call.analyzed"
    await summarize_call(d, tid, uuid.UUID(payload["call_id"]), only_if_missing=analyzed)


async def handle_notifier(d: PostCallDeps, message: Message) -> None:
    tid, payload = _ids(message)
    kind = message.body.get("type")
    if kind == "call.summarized":
        await notify_call_summary(d, tid, uuid.UUID(payload["call_id"]))
    elif kind == "transfer.failed":
        await notify_transfer_failed(d, tid, payload)
    elif kind == "callback.created":
        await notify_callback(d, tid, payload)
    elif kind == "booking.created":
        await notify_booking(d, tid, payload)


async def handle_usage(d: PostCallDeps, message: Message) -> None:
    tid, payload = _ids(message)
    if message.body.get("type") == "call.completed":
        await meter_call(d, tid, uuid.UUID(payload["call_id"]))


async def handle_recordings(d: PostCallDeps, message: Message) -> None:
    tid, payload = _ids(message)
    await store_recording(d, tid, uuid.UUID(payload["call_id"]))


HANDLERS: dict[str, Callable[[PostCallDeps, Message], Awaitable[None]]] = {
    "summarizer": handle_summarizer,
    "notifier": handle_notifier,
    "usage_meter": handle_usage,
    "recordings": handle_recordings,
}


def _register(queue: str) -> None:
    fn = HANDLERS[queue]

    @handler(queue)
    async def run(message: Message) -> None:
        d = deps()
        await once(queue, message, lambda: fn(d, message), d.engine)


for _q in HANDLERS:
    _register(_q)


@handler("reminders")
async def reminders(message: Message) -> None:
    """`{"type": "sweep"}` every few minutes (scheduler in phase 8; `python -m app.cli send-reminders`)."""
    await send_due_reminders(deps())
