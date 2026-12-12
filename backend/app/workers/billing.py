"""Billing sweeps (BUILD_SPEC 12.4), run on a schedule (CLI `billing-sweep`, `report-usage`):
- dunning: past_due tenants whose grace period ran out are paused (calls still answered, messages taken);
- usage: yesterday's call minutes per tenant as one Stripe meter event (deduplicated by identifier).

Finding tenants reads across tenants (admin engine, ids only, like the reminder sweep); each tenant's
work then runs in its own RLS session.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db.session import admin_session, tenant_session
from app.core.models import Tenant
from app.core.services import billing
from app.integrations.billing.stripe_api import BillingAPI
from app.observability.logging import get_logger
from app.settings import Settings

log = get_logger(__name__)


async def _tenant_ids(admin_engine: AsyncEngine | None, *conds: object) -> list[uuid.UUID]:
    async with admin_session(admin_engine) as db:
        return list((await db.scalars(select(Tenant.id).where(*conds))).all())  # type: ignore[arg-type]


async def dunning_sweep(
    now: datetime | None = None, engine: AsyncEngine | None = None, admin_engine: AsyncEngine | None = None
) -> list[uuid.UUID]:
    now = now or datetime.now(UTC)
    paused: list[uuid.UUID] = []
    for tid in await _tenant_ids(
        admin_engine, Tenant.billing_status == "past_due", Tenant.grace_until <= now
    ):
        async with tenant_session(tid, engine) as db:
            tenant = await db.get(Tenant, tid)
            if tenant is not None and await billing.pause_if_grace_over(db, tenant, now):
                paused.append(tid)
    return paused


async def report_usage_all(
    api: BillingAPI,
    settings: Settings,
    day: date | None = None,
    engine: AsyncEngine | None = None,
    admin_engine: AsyncEngine | None = None,
) -> dict[uuid.UUID, int]:
    day = day or (datetime.now(UTC).date() - timedelta(days=1))
    sent: dict[uuid.UUID, int] = {}
    for tid in await _tenant_ids(
        admin_engine, Tenant.stripe_customer_id.is_not(None), Tenant.billing_status != "none"
    ):
        async with tenant_session(tid, engine) as db:
            tenant = await db.get(Tenant, tid)
            if tenant is None:
                continue
            minutes = await billing.report_usage(db, api, settings, tenant, day)
            if minutes is not None:
                sent[tid] = minutes
    log.info("billing.usage_reported", tenants=len(sent), day=day.isoformat())
    return sent
