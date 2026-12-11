"""Dashboard I/O models (BUILD_SPEC 14)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.core.schemas.common import CallOut, In, JobOut, Out


class TenantBrief(Out):
    id: UUID
    name: str
    timezone: str
    business_shape: str


class MeOut(Out):
    user_id: UUID
    name: str
    email: str | None
    role: Literal["owner", "office", "technician"]
    locale: str
    tenant: TenantBrief
    technician_id: UUID | None


class HomeOut(Out):
    calls_today: int
    emergencies_today: int
    bookings_today: int
    visits_today: int
    open_callbacks: int
    revenue_recovered_cents_month: int
    recent_calls: list[CallOut]


class RecordingLink(Out):
    url: str
    expires_at: datetime


class TechJobOut(JobOut):
    customer_name: str | None = None
    customer_phone: str | None = None
    maps_url: str | None = None
    job_type_label: str | None = None


class TechStatusIn(In):
    status: Literal["dispatched", "in_progress", "completed"]
    invoiced_value_cents: int | None = Field(default=None, ge=0)
    notes: str | None = None


class TechOncallIn(In):
    on: bool


class TechOncallOut(Out):
    on_call: bool


class TechTransferOut(Out):
    call_id: UUID
    at: datetime
    status: str
    caller: str | None
    summary: str | None


class PlanOut(Out):
    code: str
    name: str
    included_minutes: int


class UsageLine(Out):
    cost_cents: int
    quantity: float


class BillingOut(Out):
    plan: PlanOut | None
    status: str
    period_start: datetime
    minutes_used: float
    usage: dict[str, UsageLine]
    stripe_customer: bool
    billing_status: str = "none"
    trial_ends_at: datetime | None = None
    grace_until: datetime | None = None


class DevLogin(Out):
    tenant_id: UUID
    tenant_name: str
    user_id: UUID
    name: str
    role: str


class DevSessionIn(In):
    tenant_id: UUID
    user_id: UUID


class DevSessionOut(Out):
    token: str
