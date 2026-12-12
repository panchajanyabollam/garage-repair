"""Integrations and plumbing (spec 5.5), Tier 1 subset. CRM/calendar connections come in phases 9-10."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import Base, IdMixin, TenantMixin, TimestampMixin
from app.core.db.ids import uuid7


class ExternalRef(IdMixin, TenantMixin, Base):
    __tablename__ = "external_refs"
    __table_args__ = (UniqueConstraint("provider", "external_id", "tenant_id"),)
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    provider: Mapped[str] = mapped_column(String(32))
    external_id: Mapped[str] = mapped_column(String(200))


class OutboxEvent(IdMixin, TenantMixin, Base):
    __tablename__ = "outbox_events"
    type: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)


class ProcessedMessage(Base):
    """Worker idempotency. Platform-level (no tenant_id): keyed by consumer + message id."""

    __tablename__ = "processed_messages"
    consumer: Mapped[str] = mapped_column(String(64), primary_key=True)
    message_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WebhookReceipt(IdMixin, TimestampMixin, Base):
    """Platform-level: received before the tenant is known."""

    __tablename__ = "webhook_receipts"
    provider: Mapped[str] = mapped_column(String(32))
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    status: Mapped[str] = mapped_column(String(16), default="received")


class UsageCost(TenantMixin, Base):
    __tablename__ = "usage_costs"
    __table_args__ = (
        PrimaryKeyConstraint("id", "occurred_at"),
        {"postgresql_partition_by": "RANGE (occurred_at)"},
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid7)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    component: Mapped[str] = mapped_column(String(16))  # telephony|retell|llm|sms|email|maps|vision
    quantity: Mapped[float] = mapped_column(Numeric(14, 4))
    unit: Mapped[str] = mapped_column(String(16))
    cost_micros: Mapped[int] = mapped_column(BigInteger)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Notification(IdMixin, TenantMixin, Base):
    """One message to one recipient. `dedupe_key` makes every send idempotent across worker retries;
    reminders are rows with `due_at` in the future (status scheduled) picked up by the reminder sweep."""

    __tablename__ = "notifications"
    __table_args__ = (UniqueConstraint("tenant_id", "dedupe_key"),)
    channel: Mapped[str] = mapped_column(String(8))  # email|sms|push
    to: Mapped[str] = mapped_column(String(320))
    template: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued|scheduled|sent|skipped|failed
    provider_ref: Mapped[str | None] = mapped_column(String(100))
    error: Mapped[str | None] = mapped_column(Text)
    dedupe_key: Mapped[str | None] = mapped_column(String(200))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    call_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class AuditLog(Base):
    """Partitioned. tenant_id is nullable (platform actions): RLS allows a tenant to see only its rows."""

    __tablename__ = "audit_log"
    __table_args__ = (
        PrimaryKeyConstraint("id", "at"),
        {"postgresql_partition_by": "RANGE (at)"},
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid7)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    actor: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(String(200))
    diff: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    ip: Mapped[str | None] = mapped_column(INET)


class WeeklyReport(IdMixin, TenantMixin, Base):
    __tablename__ = "weekly_reports"
    __table_args__ = (UniqueConstraint("tenant_id", "week_start"),)
    week_start: Mapped[date] = mapped_column(Date)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    html_s3_key: Mapped[str | None] = mapped_column(String(300))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
