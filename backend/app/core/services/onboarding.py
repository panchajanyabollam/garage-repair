"""Self-serve onboarding (BUILD_SPEC 13): signup, wizard progress, provisioning step records, go-live
checklist, call-forwarding codes. Tenant functions take a tenant-scoped session (RLS applies).

The provisioner worker (app/workers/onboarding.py) runs the steps; this module owns their records.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.db.ids import uuid7
from app.core.db.session import tenant_session
from app.core.events.outbox import emit
from app.core.events.types import EventType
from app.core.models import Call, PhoneNumber, ProvisioningStep, Tenant, User
from app.core.services import people, scheduling
from app.core.services import tenants as tenant_svc
from app.core.services.contacts import normalize_phone
from app.core.services.errors import Conflict, Invalid, NotFound

# Provisioner steps, in order (BUILD_SPEC 13). `blocking` steps must be done before go-live.
STEPS: list[tuple[str, str, bool]] = [
    ("account", "Company account and settings", True),
    ("voice_agents", "AI receptionist and backup agent", True),
    ("phone_number", "Your DoorDesk phone number", True),
    ("sms", "Text messages (A2P registration)", False),
    ("widget", "Website widget key", False),
    ("welcome_email", "Welcome email", False),
    ("test_call", "Test call", True),
    ("go_live", "Live", True),
]
STEP_KEYS = [k for k, _, _ in STEPS]
WIZARD_STEPS = ["account", "company", "team", "hours", "calendar", "plan", "voice", "number", "test"]
FINAL = frozenset({"done", "skipped"})
FORWARDING_FILE = Path(__file__).resolve().parent.parent / "config" / "forwarding.yaml"


def slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "company"
    return f"{base}-{uuid.uuid4().hex[:6]}"


def area_code(phone: str | None) -> int | None:
    if not phone:
        return None
    digits = re.sub(r"\D", "", normalize_phone(phone) or "")
    if len(digits) == 11 and digits.startswith("1"):
        return int(digits[1:4])
    return None


async def org_is_linked(clerk_org_id: str, engine: AsyncEngine | None = None) -> bool:
    from app.core.services.auth import tenant_for_clerk_org

    return await tenant_for_clerk_org(clerk_org_id, engine) is not None


async def signup(
    *,
    company_name: str,
    owner_name: str,
    owner_email: str | None,
    business_phone: str | None,
    owner_phone: str | None = None,
    business_shape: str = "team",
    timezone: str = "America/Chicago",
    languages: list[str] | None = None,
    clerk_org_id: str | None = None,
    clerk_user_id: str | None = None,
    engine: AsyncEngine | None = None,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Create the tenant (status `onboarding`), its owner and its step records. tenant.created starts the
    provisioner. Returns (tenant_id, owner user id)."""
    if business_shape not in ("solo", "team"):
        raise Invalid("business shape must be solo or team")
    if clerk_org_id and await org_is_linked(clerk_org_id, engine):
        raise Conflict("this organization already has a company")
    tenant_svc.valid_timezone(timezone)
    tenant_id = uuid7()
    code = area_code(business_phone)
    async with tenant_session(tenant_id, engine) as db:
        tenant, _ = await tenant_svc.create_tenant(
            db,
            tenant_id=tenant_id,
            name=company_name.strip(),
            slug=slugify(company_name),
            business_shape=business_shape,
            timezone=timezone,
            languages=languages or ["en"],
            actor="signup",
        )
        tenant.clerk_org_id = clerk_org_id
        tenant.onboarding = {
            "completed": ["account"],
            "business_phone": normalize_phone(business_phone) if business_phone else None,
            "area_codes": [code] if code else [],
        }
        owner = await people.create_user(
            db,
            tenant_id,
            {
                "name": owner_name.strip(),
                "email": owner_email,
                "phone": owner_phone,
                "role": "owner",
                "clerk_user_id": clerk_user_id,
            },
        )
        await people.set_business_hours(db, tenant_id, scheduling.DEFAULT_HOURS)
        for pos, (key, _, _) in enumerate(STEPS):
            db.add(
                ProvisioningStep(
                    tenant_id=tenant_id,
                    step=key,
                    position=pos,
                    status="done" if key == "account" else "pending",
                    attempts=1 if key == "account" else 0,
                    result={},
                )
            )
        await db.flush()
        return tenant_id, owner.id


# --- step records -------------------------------------------------------------------------------


async def steps(db: AsyncSession) -> list[ProvisioningStep]:
    return list((await db.scalars(select(ProvisioningStep).order_by(ProvisioningStep.position))).all())


async def step(db: AsyncSession, key: str) -> ProvisioningStep | None:
    return await db.scalar(select(ProvisioningStep).where(ProvisioningStep.step == key))


def mark(
    row: ProvisioningStep,
    status: str,
    now: datetime,
    *,
    note: str | None = None,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    row.status = status
    row.note = note[:300] if note else None
    if result is not None:
        row.result = {**(row.result or {}), **result}
    if status == "running":
        row.attempts += 1
        row.started_at = now
    else:
        row.finished_at = now
    row.last_error = error[:2000] if error else (row.last_error if status == "failed" else None)


async def request_run(db: AsyncSession, tenant_id: uuid.UUID, reason: str) -> None:
    """Ask the provisioner to (re)run: failed steps retry, waiting steps are re-checked."""
    for row in await steps(db):
        if row.status == "failed":
            row.status = "pending"
    await emit(
        db, tenant_id, EventType.PROVISIONING_REQUESTED, {"tenant_id": str(tenant_id), "reason": reason}
    )


# --- wizard -------------------------------------------------------------------------------------


async def complete_wizard_step(
    db: AsyncSession, tenant: Tenant, key: str, data: dict[str, Any] | None = None
) -> dict[str, Any]:
    if key not in WIZARD_STEPS:
        raise Invalid(f"unknown wizard step {key}")
    state = dict(tenant.onboarding or {})
    done = set(state.get("completed", [])) | {key}
    state["completed"] = [k for k in WIZARD_STEPS if k in done]
    data = data or {}
    if key == "number":
        codes = [int(c) for c in data.get("area_codes") or [] if 200 <= int(c) <= 999]
        if codes:
            state["area_codes"] = codes
        if data.get("carrier"):
            if data["carrier"] not in forwarding_carriers():
                raise Invalid("unknown carrier")
            state["carrier"] = data["carrier"]
        if data.get("forwarding_mode") in ("all", "no_answer_busy"):
            state["forwarding_mode"] = data["forwarding_mode"]
    tenant.onboarding = state
    return state


@lru_cache
def _forwarding() -> dict[str, dict[str, Any]]:
    data = yaml.safe_load(FORWARDING_FILE.read_text())
    carriers: dict[str, dict[str, Any]] = data["carriers"]
    return carriers


def forwarding_carriers() -> list[str]:
    return list(_forwarding())


def forwarding_instructions(carrier: str, e164: str) -> dict[str, Any]:
    spec = _forwarding().get(carrier)
    if spec is None:
        raise NotFound("unknown carrier")
    digits = re.sub(r"\D", "", e164)
    ten = digits[1:] if len(digits) == 11 and digits.startswith("1") else digits
    out: dict[str, Any] = {"carrier": carrier, "name": spec["name"], "kind": spec["kind"]}
    for field in ("all", "no_answer", "busy", "unreachable", "cancel_all", "cancel_conditional", "steps"):
        if field in spec:
            out[field] = str(spec[field]).replace("{n}", ten)
    return out


# --- status for the wizard and the go-live checklist --------------------------------------------


async def has_test_call(db: AsyncSession) -> bool:
    count = await db.scalar(select(func.count(Call.id)).where(Call.ended_at.is_not(None)))
    return bool(count)


async def active_number(db: AsyncSession) -> PhoneNumber | None:
    return await db.scalar(
        select(PhoneNumber).where(PhoneNumber.status == "active").order_by(PhoneNumber.created_at)
    )


async def state(db: AsyncSession, tenant: Tenant) -> dict[str, Any]:
    rows = {r.step: r for r in await steps(db)}
    number = await active_number(db)
    labels = {k: (label, blocking) for k, label, blocking in STEPS}
    checklist = []
    for key in STEP_KEYS:
        row = rows.get(key)
        label, blocking = labels[key]
        checklist.append(
            {
                "step": key,
                "label": label,
                "blocking": blocking,
                "status": row.status if row else "pending",
                "note": row.note if row else None,
                "attempts": row.attempts if row else 0,
                "error": row.last_error if row and row.status == "failed" else None,
            }
        )
    ob = tenant.onboarding or {}
    carrier = ob.get("carrier")
    return {
        "tenant_status": tenant.status,
        "billing_status": tenant.billing_status,
        "trial_ends_at": tenant.trial_ends_at,
        "completed": ob.get("completed", []),
        "wizard_steps": WIZARD_STEPS,
        "business_phone": ob.get("business_phone"),
        "area_codes": ob.get("area_codes", []),
        "carrier": carrier,
        "number": number.e164 if number else None,
        "a2p_status": number.a2p_status if number else None,
        "forwarding": forwarding_instructions(carrier, number.e164) if carrier and number else None,
        "carriers": [{"key": k, "name": v["name"]} for k, v in _forwarding().items()],
        "checklist": checklist,
        "live": tenant.status == "live",
    }


async def owner_emails(db: AsyncSession) -> list[tuple[str, str]]:
    rows = (await db.execute(select(User.name, User.email).where(User.role == "owner"))).all()
    return [(n, e) for n, e in rows if e]
