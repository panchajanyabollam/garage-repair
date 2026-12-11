"""Plans, feature gating, Stripe Checkout/Portal, webhook -> tenant status, dunning, metered usage
(BUILD_SPEC 12.4). Tenant functions take a tenant-scoped session (RLS applies).

Stripe is the source of truth for money; we mirror what we need on `tenants` (billing_status,
trial_ends_at, grace_until, plan_id, stripe ids). Webhooks find the tenant through the narrow
`stripe_lookup` policy (migration 0006): a transaction that sets `app.lookup_stripe_customer` can read
exactly the tenant row with that customer id.

Dunning: `invoice.payment_failed` (or a past_due/unpaid subscription) starts a grace period
(BILLING_GRACE_DAYS). When it runs out the tenant is `paused`: calls are still answered by a
message-taking agent (BUILD_SPEC 2.3), never dropped. Payment restores the previous status.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.db.session import platform_session, tenant_session
from app.core.events.outbox import emit
from app.core.events.types import EventType
from app.core.models import Call, Plan, Tenant
from app.core.services.errors import Invalid, PlanLimit
from app.integrations.billing.stripe_api import BillingAPI
from app.observability.logging import get_logger
from app.settings import Settings

log = get_logger(__name__)

DEFAULT_PLAN_CODE = "tier1"  # features before a plan is chosen (onboarding)
GOOD_STANDING = frozenset({"trialing", "active"})
SUB_STATUS = {
    "trialing": "trialing",
    "active": "active",
    "past_due": "past_due",
    "unpaid": "past_due",
    "canceled": "canceled",
    "incomplete_expired": "canceled",
    "paused": "canceled",  # Stripe pauses a trial that ended without a payment method
}


# --- plans and gating ---------------------------------------------------------------------------


async def plan_by_code(db: AsyncSession, code: str) -> Plan | None:
    return await db.scalar(select(Plan).where(Plan.code == code))


async def tenant_plan(db: AsyncSession, tenant: Tenant) -> Plan | None:
    if tenant.plan_id is not None:
        return await db.get(Plan, tenant.plan_id)
    return await plan_by_code(db, DEFAULT_PLAN_CODE)


async def features(db: AsyncSession, tenant: Tenant) -> dict[str, Any]:
    plan = await tenant_plan(db, tenant)
    return dict(plan.features) if plan else {}


async def require_feature(db: AsyncSession, tenant: Tenant, key: str) -> None:
    if not (await features(db, tenant)).get(key):
        raise PlanLimit(f"your plan doesn't include {key.replace('_', ' ')}")


async def check_limit(db: AsyncSession, tenant: Tenant, key: str, current: int) -> None:
    """Raise if adding one more `key` (users, numbers, ...) would go over the plan's limit."""
    plan = await tenant_plan(db, tenant)
    limit = (plan.limits if plan else {}).get(key)
    if limit is not None and current >= int(limit):
        raise PlanLimit(f"your plan allows {limit} {key}; upgrade to add more")


def price_ids(settings: Settings, plan: Plan) -> dict[str, str]:
    prices = settings.STRIPE_PRICES.get(plan.code) or {
        k: str(v) for k, v in (plan.stripe_price_ids or {}).items()
    }
    if not prices.get("base"):
        backend = settings.BILLING_BACKEND or ("fake" if settings.USE_FAKES else "stripe")
        if backend != "fake":
            raise Invalid(f"billing isn't set up for plan {plan.code} yet")
        prices = {"base": f"price_fake_{plan.code}_base", "metered": f"price_fake_{plan.code}_minutes"}
    return prices


# --- checkout and portal ------------------------------------------------------------------------


async def ensure_customer(db: AsyncSession, api: BillingAPI, tenant: Tenant, email: str | None) -> str:
    if tenant.stripe_customer_id:
        return tenant.stripe_customer_id
    customer = await api.create_customer(
        name=tenant.name,
        email=email,
        metadata={"tenant_id": str(tenant.id)},
        idempotency_key=f"customer-{tenant.id}",
    )
    tenant.stripe_customer_id = str(customer["id"])
    await db.flush()
    return tenant.stripe_customer_id


async def start_checkout(
    db: AsyncSession,
    api: BillingAPI,
    settings: Settings,
    tenant: Tenant,
    plan_code: str,
    email: str | None,
) -> str:
    plan = await plan_by_code(db, plan_code)
    if plan is None:
        raise Invalid(f"unknown plan {plan_code}")
    prices = price_ids(settings, plan)
    customer = await ensure_customer(db, api, tenant, email)
    items: list[dict[str, Any]] = [{"price": prices["base"], "quantity": 1}]
    if prices.get("metered"):
        items.append({"price": prices["metered"]})  # metered prices take no quantity
    meta = {"tenant_id": str(tenant.id), "plan_code": plan.code}
    web = settings.PUBLIC_WEB_URL.rstrip("/")
    subscription_data: dict[str, Any] = {"metadata": meta}
    if settings.BILLING_TRIAL_DAYS > 0 and tenant.billing_status == "none":
        subscription_data["trial_period_days"] = settings.BILLING_TRIAL_DAYS
    session = await api.create_checkout_session(
        {
            "mode": "subscription",
            "customer": customer,
            "client_reference_id": str(tenant.id),
            "line_items": items,
            "subscription_data": subscription_data,
            "metadata": meta,
            "success_url": f"{web}/signup?checkout=success",
            "cancel_url": f"{web}/signup?checkout=cancelled",
        }
    )
    tenant.onboarding = {**(tenant.onboarding or {}), "checkout_plan": plan.code}
    return str(session["url"])


async def portal_url(db: AsyncSession, api: BillingAPI, settings: Settings, tenant: Tenant) -> str:
    if not tenant.stripe_customer_id:
        raise Invalid("choose a plan first")
    out = await api.create_portal_session(
        customer=tenant.stripe_customer_id, return_url=f"{settings.PUBLIC_WEB_URL.rstrip('/')}/app/billing"
    )
    return str(out["url"])


# --- webhooks -----------------------------------------------------------------------------------


async def tenant_for_customer(customer_id: str, engine: AsyncEngine | None = None) -> uuid.UUID | None:
    async with platform_session(engine) as db:
        await db.execute(
            text("SELECT set_config('app.lookup_stripe_customer', :c, true)"), {"c": customer_id}
        )
        return await db.scalar(select(Tenant.id).where(Tenant.stripe_customer_id == customer_id))


def _ts(value: Any) -> datetime | None:
    return datetime.fromtimestamp(int(value), UTC) if value else None


def _restore_status(tenant: Tenant) -> None:
    if tenant.status == "paused":
        tenant.status = "live" if tenant.live_at else "onboarding"


def _start_grace(tenant: Tenant, now: datetime, settings: Settings) -> None:
    tenant.billing_status = "past_due"
    if tenant.grace_until is None:
        tenant.grace_until = now + timedelta(days=settings.BILLING_GRACE_DAYS)


async def _apply_subscription(
    db: AsyncSession, tenant: Tenant, sub: dict[str, Any], now: datetime, settings: Settings
) -> None:
    status = SUB_STATUS.get(str(sub.get("status")), tenant.billing_status)
    if sub.get("id"):
        tenant.stripe_subscription_id = str(sub["id"])
    code = (sub.get("metadata") or {}).get("plan_code")
    if code and (plan := await plan_by_code(db, str(code))) is not None:
        tenant.plan_id = plan.id
    tenant.trial_ends_at = _ts(sub.get("trial_end")) or tenant.trial_ends_at
    if status in GOOD_STANDING:
        tenant.billing_status, tenant.grace_until = status, None
        _restore_status(tenant)
    elif status == "past_due":
        _start_grace(tenant, now, settings)
    elif status == "canceled":
        tenant.billing_status = "canceled"
        if tenant.status in ("onboarding", "live"):
            tenant.status = "paused"


@dataclass
class WebhookOutcome:
    tenant_id: uuid.UUID | None
    handled: bool


async def apply_event(
    event: dict[str, Any], settings: Settings, now: datetime, engine: AsyncEngine | None = None
) -> WebhookOutcome:
    """Mirror a verified Stripe event onto the tenant. Idempotent (state, not increments)."""
    etype = str(event.get("type"))
    obj: dict[str, Any] = (event.get("data") or {}).get("object") or {}
    customer = obj.get("customer")
    if not isinstance(customer, str):
        return WebhookOutcome(None, False)
    tenant_id = await tenant_for_customer(customer, engine)
    if tenant_id is None:
        log.warning("billing.unknown_customer", event_type=etype)
        return WebhookOutcome(None, False)
    async with tenant_session(tenant_id, engine) as db:
        tenant = await db.get(Tenant, tenant_id)
        assert tenant is not None
        before = (tenant.billing_status, tenant.status, tenant.plan_id)
        if etype == "checkout.session.completed":
            if obj.get("subscription"):
                tenant.stripe_subscription_id = str(obj["subscription"])
            code = (obj.get("metadata") or {}).get("plan_code")
            if code and (plan := await plan_by_code(db, str(code))) is not None:
                tenant.plan_id = plan.id
            if tenant.billing_status in ("none", "canceled"):
                tenant.billing_status = "trialing" if settings.BILLING_TRIAL_DAYS > 0 else "active"
            completed = set((tenant.onboarding or {}).get("completed", [])) | {"plan"}
            tenant.onboarding = {**(tenant.onboarding or {}), "completed": sorted(completed)}
            _restore_status(tenant)
        elif etype in ("customer.subscription.created", "customer.subscription.updated"):
            await _apply_subscription(db, tenant, obj, now, settings)
        elif etype == "customer.subscription.deleted":
            await _apply_subscription(db, tenant, {**obj, "status": "canceled"}, now, settings)
        elif etype == "invoice.payment_failed":
            _start_grace(tenant, now, settings)
        elif etype in ("invoice.paid", "invoice.payment_succeeded"):
            if tenant.billing_status == "past_due":
                tenant.billing_status, tenant.grace_until = "active", None
                _restore_status(tenant)
        else:
            return WebhookOutcome(tenant_id, False)
        after = (tenant.billing_status, tenant.status, tenant.plan_id)
        if after != before:
            await emit(
                db,
                tenant_id,
                EventType.TENANT_BILLING_CHANGED,
                {
                    "tenant_id": str(tenant_id),
                    "billing_status": tenant.billing_status,
                    "status": tenant.status,
                },
            )
        log.info("billing.event_applied", event_type=etype, billing_status=tenant.billing_status)
    return WebhookOutcome(tenant_id, True)


async def pause_if_grace_over(db: AsyncSession, tenant: Tenant, now: datetime) -> bool:
    if (
        tenant.billing_status == "past_due"
        and tenant.grace_until is not None
        and tenant.grace_until <= now
        and tenant.status in ("onboarding", "live")
    ):
        tenant.status = "paused"
        await emit(
            db,
            tenant.id,
            EventType.TENANT_BILLING_CHANGED,
            {"tenant_id": str(tenant.id), "billing_status": tenant.billing_status, "status": "paused"},
        )
        log.info("billing.paused_after_grace")
        return True
    return False


# --- metered usage ------------------------------------------------------------------------------


def day_window(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=UTC)
    return start, start + timedelta(days=1)


async def call_minutes(db: AsyncSession, day: date) -> int:
    """Billable minutes for one UTC day: each call rounded up to the minute (calls with a duration)."""
    start, end = day_window(day)
    rows = (
        await db.scalars(
            select(Call.duration_s).where(
                Call.started_at >= start, Call.started_at < end, Call.duration_s.is_not(None)
            )
        )
    ).all()
    return sum(math.ceil(int(s) / 60) for s in rows if s and s > 0)


async def report_usage(
    db: AsyncSession, api: BillingAPI, settings: Settings, tenant: Tenant, day: date
) -> int | None:
    """Send the day's minutes as one meter event. `identifier` = tenant + day, so a re-run is a no-op at
    Stripe. Included minutes are priced in Stripe (graduated price tier), not subtracted here."""
    if not tenant.stripe_customer_id or tenant.billing_status == "none":
        return None
    minutes = await call_minutes(db, day)
    start, _ = day_window(day)
    await api.create_meter_event(
        event_name=settings.STRIPE_METER_EVENT_NAME,
        customer=tenant.stripe_customer_id,
        value=minutes,
        identifier=f"minutes-{tenant.id}-{day.isoformat()}",
        timestamp=int((start + timedelta(hours=23, minutes=59)).timestamp()),
    )
    return minutes
