"""/v1/agent/*: the agent's typed tools (spec 6, 8.2). Same services, compact LLM-friendly responses.

Service token with scope "agent" required. The agent never touches the database directly.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.api.deps import Cfg, Db, Holds, Now, TenantId, idempotent
from app.core.auth.service_tokens import require_scope
from app.core.models import Conversation, Job, Tenant, UsageCost
from app.core.schemas.common import BookingIn, CallbackIn, In, Urgency
from app.core.services import contacts as contact_svc
from app.core.services import geo, people, scheduling, work
from app.core.services.errors import NotFound
from app.core.services.scheduling import load_calendar, window_label
from app.observability.logging import get_logger

log = get_logger(__name__)

router = APIRouter(prefix="/v1/agent", tags=["agent"], dependencies=[Depends(require_scope("agent"))])


class AvailabilityQuery(In):
    urgency: Urgency = "routine"
    preferred_date: date | None = None
    language: str = "en"


class LookupIn(In):
    phone: str


class JobRef(In):
    job_id: UUID


class RescheduleAgentIn(In):
    job_id: UUID
    window_start: datetime
    hold_token: str | None = None


class ServiceAreaIn(In):
    address: dict[str, Any]


class ConversationStartIn(In):
    channel: Literal["voice", "sms", "email", "chat", "lead"]
    phone: str | None = None
    config_version: str | None = None


class TurnIn(In):
    role: Literal["caller", "agent", "tool", "system"]
    text: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)


class ConversationCloseIn(In):
    outcome: str
    triage_level: Urgency | None = None
    language: str | None = None
    summary: str = ""


class UsageIn(In):
    conversation_id: UUID | None = None
    call_id: UUID | None = None
    component: Literal["llm", "retell", "sms", "email", "maps", "vision"] = "llm"
    quantity: float = Field(ge=0)
    unit: str = "tokens"
    cost_micros: int = Field(ge=0)
    latency_ms: int | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class Labeled(BaseModel):
    code: str
    en: str
    es: str


class TriageRuleOut(BaseModel):
    level: str
    reason: str
    llm_criteria: str
    keywords: dict[str, list[str]]


class FaqOut(BaseModel):
    key: str
    question: dict[str, str]
    answer: dict[str, str]


class PriceRange(BaseModel):
    job_type: str
    min_cents: int
    max_cents: int


class AgentContext(BaseModel):
    """Everything the agent's prompt and guardrails need, in one call at conversation start."""

    company_name: str
    agent_name: str
    persona_tone: str
    trade_name: dict[str, str]
    languages: list[str]
    timezone: str
    now_local: str
    weekday_local: str
    open_now: bool
    oncall_available: bool
    job_types: list[str]
    job_type_labels: list[Labeled]
    greeting: dict[str, str]
    trade_rules: list[str]
    safety_advice: dict[str, str] | None
    forbidden_advice_patterns: list[str]
    triage: list[TriageRuleOut]
    intake_required: list[str]
    intake_helpful: list[dict[str, str]]
    faq: list[FaqOut]
    allow_booking: bool
    quote_prices: bool
    price_ranges: list[PriceRange]
    urgent_after_hours: str
    transfer_fallback: str
    config_version: str


@router.get("/context", response_model=AgentContext)
async def context(db: Db, cfg: Cfg, now: Now) -> AgentContext:
    cal = await load_calendar(db, cfg)
    pack = cfg.pack
    local = now.astimezone(ZoneInfo(cfg.timezone))
    company = cfg.company_name
    bp = cfg.policies.booking_policy
    open_now = cal.is_open(now)
    # Why a call was handled as in or after hours (no PII).
    log.info("agent.context", timezone=cfg.timezone, local=local.strftime("%a %H:%M"), open_now=open_now)
    return AgentContext(
        company_name=company,
        agent_name=cfg.agent_name,
        persona_tone=pack.persona.tone,
        trade_name=pack.trade_name.model_dump(),
        languages=cfg.languages,
        timezone=cfg.timezone,
        now_local=local.strftime("%Y-%m-%d %H:%M"),
        weekday_local=local.strftime("%A"),
        open_now=open_now,
        oncall_available=bool(
            await people.ring_list(db, list(cfg.policies.transfer_policy.ring_sequence), now)
        ),
        job_types=pack.job_codes,
        job_type_labels=[Labeled(code=j.code, en=j.label.en, es=j.label.es) for j in pack.job_types],
        greeting={
            lang: getattr(pack.greeting, lang).format(company=company, agent_name=cfg.agent_name)
            for lang in ("en", "es")
        },
        trade_rules=pack.trade_rules,
        safety_advice=pack.safety_advice.model_dump() if pack.safety_advice else None,
        forbidden_advice_patterns=pack.forbidden_advice_patterns,
        triage=[
            TriageRuleOut(
                level=r.level,
                reason=r.reason,
                llm_criteria=r.llm_criteria,
                keywords={k: list(v) for k, v in r.keywords.items()},
            )
            for r in pack.triage
        ],
        intake_required=pack.intake.common_required,
        intake_helpful=[h.model_dump() for h in pack.intake.helpful],
        faq=[
            FaqOut(key=f.key, question=f.question.model_dump(), answer=f.answer.model_dump())
            for f in pack.faq
        ],
        allow_booking=bp.allow_booking,
        quote_prices=bp.quote_prices,
        price_ranges=[
            PriceRange(job_type=c.job_type, min_cents=c.min_cents, max_cents=c.max_cents)
            for c in pack.catalog
        ]
        if bp.quote_prices
        else [],
        urgent_after_hours=cfg.policies.transfer_policy.urgent_after_hours,
        transfer_fallback=cfg.policies.transfer_policy.fallback,
        config_version=cfg.config_version,
    )


@router.post("/check_availability")
async def check_availability(
    body: AvailabilityQuery, db: Db, cfg: Cfg, holds: Holds, now: Now
) -> dict[str, Any]:
    windows = await scheduling.availability(
        db, cfg, holds, urgency=body.urgency, preferred_date=body.preferred_date, limit=4, now=now
    )
    tz = ZoneInfo(cfg.timezone)
    return {
        "windows": [
            {
                "window_start": w.start.isoformat(),
                "label": window_label(w.start, w.end, tz, body.language),
                "hold_token": w.hold_token,
            }
            for w in windows
        ],
        "note": "" if windows else "no open windows; offer a callback",
    }


@router.post("/create_booking", status_code=201)
async def create_booking(
    request: Request, body: BookingIn, tenant_id: TenantId, db: Db, cfg: Cfg, holds: Holds, now: Now
) -> JSONResponse:
    async def run() -> Any:
        job = await scheduling.create_booking(db, cfg, holds, **body.model_dump(), now=now)
        assert job.window_start and job.window_end
        tz = ZoneInfo(cfg.timezone)
        return {
            "booking_id": str(job.id),
            "job_type": job.job_type,
            "window": window_label(job.window_start, job.window_end, tz, body.language or "en"),
        }

    return await idempotent(request, db, tenant_id, body, run, status_code=201)


@router.post("/schedule_callback", status_code=201)
async def schedule_callback(request: Request, body: CallbackIn, tenant_id: TenantId, db: Db) -> JSONResponse:
    async def run() -> Any:
        cb = await work.create_callback(db, tenant_id, **body.model_dump())
        return {"callback_id": str(cb.id), "status": cb.status, "urgency": cb.urgency}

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
    lang = contact.language or "en"
    return {
        "found": True,
        "name": contact.name,
        "language": contact.language,
        "address": (contact.addresses or [None])[-1],
        "upcoming_jobs": [
            {
                "job_id": str(j.id),
                "job_type": j.job_type,
                "window": window_label(j.window_start, j.window_end, tz, lang)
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
    request: Request,
    body: RescheduleAgentIn,
    tenant_id: TenantId,
    db: Db,
    cfg: Cfg,
    holds: Holds,
    now: Now,
) -> JSONResponse:
    async def run() -> Any:
        job = await scheduling.reschedule_booking(
            db, cfg, holds, body.job_id, window_start=body.window_start, hold_token=body.hold_token, now=now
        )
        assert job.window_start and job.window_end
        return {
            "booking_id": str(job.id),
            "window": window_label(job.window_start, job.window_end, ZoneInfo(cfg.timezone)),
        }

    return await idempotent(request, db, tenant_id, body, run)


@router.get("/oncall")
async def oncall(db: Db, cfg: Cfg, now: Now) -> dict[str, Any]:
    """Ring list for transfers, in transfer_policy order (on-call techs, then owner...). Phone numbers are
    needed by the voice channel to transfer."""
    return {"ring_list": await people.ring_list(db, list(cfg.policies.transfer_policy.ring_sequence), now)}


@router.post("/check_service_area")
async def check_service_area(body: ServiceAreaIn, tenant_id: TenantId, db: Db) -> dict[str, Any]:
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        raise NotFound("tenant not found")
    res = geo.check_service_area(tenant.service_area or {}, tenant.address, body.address)
    return {"in_area": res.in_area, "reason": res.reason}


@router.post("/conversations", status_code=201)
async def start_conversation(body: ConversationStartIn, tenant_id: TenantId, db: Db) -> dict[str, Any]:
    contact = await contact_svc.find_by_phone(db, body.phone) if body.phone else None
    conv = await work.start_conversation(
        db, tenant_id, body.channel, contact.id if contact else None, body.config_version
    )
    return {"conversation_id": str(conv.id), "contact_id": str(contact.id) if contact else None}


@router.post("/conversations/{conversation_id}/turns", status_code=201)
async def add_turn(
    conversation_id: UUID, body: TurnIn, tenant_id: TenantId, db: Db, now: Now
) -> dict[str, Any]:
    direction = "inbound" if body.role == "caller" else "outbound"
    item = await work.add_interaction(
        db,
        tenant_id,
        conversation_id,
        direction=direction,
        content={
            "type": "turn",
            "role": body.role,
            "text": body.text,
            **({"meta": body.meta} if body.meta else {}),
        },
        occurred_at=now,
    )
    return {"interaction_id": str(item.id)}


@router.post("/conversations/{conversation_id}/close")
async def close_conversation(
    conversation_id: UUID, body: ConversationCloseIn, tenant_id: TenantId, db: Db, now: Now
) -> dict[str, Any]:
    conv = await db.get(Conversation, conversation_id)
    if conv is None:
        raise NotFound("conversation not found")
    conv.status = "closed"
    conv.last_activity_at = now
    await work.add_interaction(
        db,
        tenant_id,
        conversation_id,
        direction="outbound",
        content={"type": "outcome", **body.model_dump()},
        # strictly after the last turn so transcripts sort correctly
        occurred_at=now + timedelta(microseconds=1),
    )
    return {"conversation_id": str(conv.id), "status": conv.status}


@router.post("/usage", status_code=201)
async def record_usage(body: UsageIn, tenant_id: TenantId, db: Db, now: Now) -> dict[str, Any]:
    db.add(UsageCost(tenant_id=tenant_id, occurred_at=now, **body.model_dump()))
    await db.flush()
    return {"ok": True}
