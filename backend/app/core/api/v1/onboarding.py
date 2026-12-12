"""Self-serve signup, onboarding wizard, plans/checkout/portal and the Stripe webhook (BUILD_SPEC 12.4, 13).
Thin: services in core/services/onboarding.py and billing.py do the work."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.api.deps import Db, TenantId
from app.core.auth import dev_session
from app.core.auth.principal import AnyUser, Owner
from app.core.db.session import tenant_session
from app.core.models import Plan, Tenant, User
from app.core.schemas.onboarding import (
    CheckoutIn,
    ForwardingOut,
    OnboardingOut,
    PlanInfo,
    SignupIn,
    SignupOut,
    UrlOut,
    WizardStepIn,
)
from app.core.services import billing, webhooks
from app.core.services import onboarding as svc
from app.core.services.errors import Invalid, NotFound
from app.integrations.billing.stripe_api import BillingAPI, SignatureError, build_billing_api, verify_webhook
from app.observability.logging import get_logger
from app.settings import Env, Settings

log = get_logger(__name__)
router = APIRouter(prefix="/v1", tags=["onboarding"])


def _settings(request: Request) -> Settings:
    s: Settings = request.app.state.settings
    return s


def billing_api(request: Request) -> BillingAPI:
    api: BillingAPI | None = getattr(request.app.state, "billing", None)
    if api is None:
        api = build_billing_api(_settings(request))
        request.app.state.billing = api
    return api


def _now(request: Request) -> datetime:
    clock = getattr(request.app.state, "clock", None)
    return clock() if clock else datetime.now(UTC)


def _engine(request: Request) -> Any:
    return getattr(request.app.state, "db_engine", None)


# --- signup -------------------------------------------------------------------------------------


@router.post("/signup", response_model=SignupOut, status_code=201)
async def signup(request: Request, body: SignupIn) -> dict[str, Any]:
    """Signed-in Clerk user + an organization that has no company yet -> new company (owner = caller)."""
    session = getattr(request.state, "clerk_session", None)
    if session is None:
        raise HTTPException(401, "sign in first")
    if not session.org_id:
        raise HTTPException(403, "create or choose an organization first")
    tid, uid = await svc.signup(
        **body.model_dump(),
        clerk_org_id=session.org_id,
        clerk_user_id=session.user_id,
        engine=_engine(request),
    )
    log.info("onboarding.signup", tenant_id=str(tid))
    return {"tenant_id": tid, "user_id": uid}


@router.post("/dev/signup", response_model=SignupOut, status_code=201)
async def dev_signup(request: Request, body: SignupIn) -> dict[str, Any]:
    """Local/CI signup without Clerk: returns a dev session for the new owner. Never in staging/prod."""
    settings = _settings(request)
    if not dev_session.enabled(settings):
        raise HTTPException(404, "not found")
    tid, uid = await svc.signup(**body.model_dump(), engine=_engine(request))
    return {"tenant_id": tid, "user_id": uid, "token": dev_session.issue(settings, tid, uid)}


# --- wizard -------------------------------------------------------------------------------------


async def _tenant(db: AsyncSession, tenant_id: uuid.UUID) -> Tenant:
    tenant = await db.get(Tenant, tenant_id)
    if tenant is None:
        raise NotFound("tenant not found")
    return tenant


@router.get("/onboarding", response_model=OnboardingOut, dependencies=[Owner])
async def get_onboarding(db: Db, tenant_id: TenantId) -> dict[str, Any]:
    return await svc.state(db, await _tenant(db, tenant_id))


@router.post("/onboarding/steps/{key}", response_model=OnboardingOut, dependencies=[Owner])
async def complete_step(key: str, body: WizardStepIn, db: Db, tenant_id: TenantId) -> dict[str, Any]:
    tenant = await _tenant(db, tenant_id)
    await svc.complete_wizard_step(db, tenant, key, body.data)
    if key in ("number", "test"):
        await svc.request_run(db, tenant_id, f"wizard:{key}")
    await db.flush()
    return await svc.state(db, tenant)


@router.post("/onboarding/provisioning/retry", response_model=OnboardingOut, dependencies=[Owner])
async def retry_provisioning(db: Db, tenant_id: TenantId) -> dict[str, Any]:
    """Re-run the provisioner: failed steps retry from where they stopped; waiting steps are re-checked."""
    await svc.request_run(db, tenant_id, "manual")
    await db.flush()
    return await svc.state(db, await _tenant(db, tenant_id))


@router.get("/onboarding/forwarding/{carrier}", response_model=ForwardingOut, dependencies=[Owner])
async def forwarding(carrier: str, db: Db) -> dict[str, Any]:
    number = await svc.active_number(db)
    if number is None:
        raise Invalid("your DoorDesk number isn't ready yet")
    return svc.forwarding_instructions(carrier, number.e164)


# --- plans, checkout, portal --------------------------------------------------------------------


@router.get("/plans", response_model=list[PlanInfo])
async def plans(db: Db, _: AnyUser) -> list[Plan]:
    return list((await db.scalars(select(Plan).order_by(Plan.included_minutes))).all())


@router.post("/billing/checkout", response_model=UrlOut, dependencies=[Owner])
async def checkout(
    request: Request, body: CheckoutIn, db: Db, tenant_id: TenantId, p: AnyUser
) -> dict[str, str]:
    tenant = await _tenant(db, tenant_id)
    user = await db.get(User, p.user_id) if p.user_id else None
    url = await billing.start_checkout(
        db, billing_api(request), _settings(request), tenant, body.plan_code, user.email if user else None
    )
    return {"url": url}


@router.post("/billing/portal", response_model=UrlOut, dependencies=[Owner])
async def portal(request: Request, db: Db, tenant_id: TenantId) -> dict[str, str]:
    url = await billing.portal_url(db, billing_api(request), _settings(request), await _tenant(db, tenant_id))
    return {"url": url}


def fake_checkout_allowed(settings: Settings) -> bool:
    """Stand-in billing also runs on staging (Stripe isn't available yet); production never fakes payment."""
    backend = settings.BILLING_BACKEND or ("fake" if settings.USE_FAKES else "stripe")
    return backend == "fake" and settings.ENV != Env.production


@router.post("/dev/billing/complete-checkout", response_model=OnboardingOut, dependencies=[Owner])
async def dev_complete_checkout(request: Request, tenant_id: TenantId) -> dict[str, Any]:
    """Fake billing only: act as Stripe finishing Checkout (completed + trialing subscription)."""
    settings = _settings(request)
    if not fake_checkout_allowed(settings):
        raise HTTPException(404, "not found")
    engine = _engine(request)
    async with tenant_session(tenant_id, engine) as db:
        tenant = await _tenant(db, tenant_id)
        customer = tenant.stripe_customer_id
        code = (tenant.onboarding or {}).get("checkout_plan") or billing.DEFAULT_PLAN_CODE
    if not customer:
        raise Invalid("start checkout first")
    meta = {"tenant_id": str(tenant_id), "plan_code": code}
    now = _now(request)
    sub_id = f"sub_fake_{tenant_id.hex[:12]}"
    trial_end = int(now.timestamp()) + settings.BILLING_TRIAL_DAYS * 86400
    completed = {"customer": customer, "subscription": sub_id, "metadata": meta}
    sub = {"id": sub_id, "customer": customer, "status": "trialing", "trial_end": trial_end, "metadata": meta}
    for etype, obj in (("checkout.session.completed", completed), ("customer.subscription.created", sub)):
        await billing.apply_event({"type": etype, "data": {"object": obj}}, settings, now, engine)
    async with tenant_session(tenant_id, engine) as db:
        return await svc.state(db, await _tenant(db, tenant_id))


# --- Stripe webhook -----------------------------------------------------------------------------


@router.post("/webhooks/stripe", include_in_schema=False)
async def stripe_webhook(request: Request) -> dict[str, Any]:
    settings = _settings(request)
    if settings.STRIPE_WEBHOOK_SECRET is None:
        raise HTTPException(503, "stripe webhook not configured")
    payload = await request.body()  # raw bytes: the signature covers them exactly
    try:
        event = verify_webhook(
            payload,
            request.headers.get("stripe-signature"),
            settings.STRIPE_WEBHOOK_SECRET.get_secret_value(),
        )
    except SignatureError as exc:
        log.warning("billing.bad_signature", reason=str(exc))
        raise HTTPException(400, "invalid signature") from exc
    event_id = str(event.get("id") or "")
    engine = _engine(request)
    if event_id and await webhooks.seen("stripe", event_id, engine):
        return {"ok": True, "duplicate": True}
    started = time.monotonic()
    outcome = await billing.apply_event(event, settings, _now(request), engine)
    if event_id:
        await webhooks.record("stripe", event_id, engine=engine)
    log.info(
        "billing.webhook",
        event_type=event.get("type"),
        handled=outcome.handled,
        ms=round((time.monotonic() - started) * 1000),
    )
    return {"ok": True, "handled": outcome.handled}
