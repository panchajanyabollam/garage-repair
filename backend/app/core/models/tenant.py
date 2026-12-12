"""Tenant and people (spec 5.2)."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import Base, IdMixin, TenantMixin, TimestampMixin


class Tenant(IdMixin, TimestampMixin, Base):
    """RLS on `id` (the row *is* the tenant)."""

    __tablename__ = "tenants"
    name: Mapped[str] = mapped_column(String(200))
    legal_name: Mapped[str | None] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="onboarding")
    timezone: Mapped[str] = mapped_column(String(64), default="America/Chicago")
    locale_default: Mapped[str] = mapped_column(String(8), default="en")
    languages: Mapped[list[str]] = mapped_column(ARRAY(String(8)), default=lambda: ["en", "es"])
    vertical_pack_key: Mapped[str] = mapped_column(String(64), default="garage_doors")
    pack_version: Mapped[int] = mapped_column(Integer, default=1)
    plan_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("plans.id"))
    stripe_customer_id: Mapped[str | None] = mapped_column(String(64))
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(64))
    clerk_org_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    business_shape: Mapped[str] = mapped_column(String(8), default="team")  # solo|team
    address: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    service_area: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)  # zips, radius_km, polygon
    live_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Billing (Stripe mirror, BUILD_SPEC 12.4): none|trialing|active|past_due|canceled
    billing_status: Mapped[str] = mapped_column(String(16), default="none", server_default="none")
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    grace_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # dunning: then paused
    # Signup wizard progress (BUILD_SPEC 13): {"completed": [...], "area_codes": [...], "carrier": ...}
    onboarding: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class TenantSettings(TenantMixin, Base):
    __tablename__ = "tenant_settings"
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="RESTRICT"), primary_key=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    policies: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class TenantSettingsHistory(IdMixin, TenantMixin, Base):
    __tablename__ = "tenant_settings_history"
    __table_args__ = (UniqueConstraint("tenant_id", "version"),)
    version: Mapped[int] = mapped_column(Integer)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB)
    policies: Mapped[dict[str, Any]] = mapped_column(JSONB)
    changed_by: Mapped[str | None] = mapped_column(String(100))


class BusinessHours(IdMixin, TenantMixin, Base):
    __tablename__ = "business_hours"
    weekday: Mapped[int] = mapped_column(SmallInteger)  # 0=Mon .. 6=Sun
    open_time: Mapped[time] = mapped_column(Time)
    close_time: Mapped[time] = mapped_column(Time)


class Holiday(IdMixin, TenantMixin, Base):
    __tablename__ = "holidays"
    __table_args__ = (UniqueConstraint("tenant_id", "date"),)
    date: Mapped[date] = mapped_column(Date)
    label: Mapped[str] = mapped_column(String(100))


class User(IdMixin, TenantMixin, Base):
    __tablename__ = "users"
    clerk_user_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(20))
    role: Mapped[str] = mapped_column(String(16))  # owner|office|technician
    locale: Mapped[str] = mapped_column(String(8), default="en")
    notify_prefs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Technician(IdMixin, TenantMixin, Base):
    __tablename__ = "technicians"
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(200))
    phone: Mapped[str] = mapped_column(String(20))
    skills: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    home_base: Mapped[dict[str, Any] | None] = mapped_column(JSONB)  # {lat, lng}; PostGIS later if needed
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    color: Mapped[str | None] = mapped_column(String(16))


class OncallSchedule(IdMixin, TenantMixin, Base):
    __tablename__ = "oncall_schedules"
    technician_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("technicians.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    priority: Mapped[int] = mapped_column(SmallInteger, default=1)


class OncallOverride(IdMixin, TenantMixin, Base):
    __tablename__ = "oncall_overrides"
    technician_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("technicians.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)


class ProvisioningStep(IdMixin, TenantMixin, Base):
    """One recorded provisioner step (BUILD_SPEC 13): idempotent, retried, resumable, visible in admin.
    status: pending|running|done|waiting|failed|skipped. `waiting` = needs something outside our control
    (a test call, A2P approval, billing) and is re-checked on the next run."""

    __tablename__ = "provisioning_steps"
    __table_args__ = (UniqueConstraint("tenant_id", "step"),)
    step: Mapped[str] = mapped_column(String(32))
    position: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(String(300))
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PhoneVerification(IdMixin, TenantMixin, Base):
    """A one-time code read out by phone to prove a staff number is real and theirs. Only numbers with a
    `verified` row get live emergency transfers. status: calling|verified|failed|expired."""

    __tablename__ = "phone_verifications"
    e164: Mapped[str] = mapped_column(String(20), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="calling")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    retell_call_id: Mapped[str | None] = mapped_column(String(64))
    requested_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
