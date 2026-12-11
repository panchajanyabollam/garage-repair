"""Customers, conversations, work (spec 5.4). Tier 1 tables; quotes/leads/reviews arrive with their phases."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, PrimaryKeyConstraint, String, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import Base, IdMixin, TenantMixin
from app.core.db.ids import uuid7


class Contact(IdMixin, TenantMixin, Base):
    __tablename__ = "contacts"
    name: Mapped[str | None] = mapped_column(String(200))
    phones: Mapped[list[str]] = mapped_column(ARRAY(String(20)), default=list)
    emails: Mapped[list[str]] = mapped_column(ARRAY(String(320)), default=list)
    addresses: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    language: Mapped[str | None] = mapped_column(String(8))
    tags: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    sms_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    sms_opt_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str | None] = mapped_column(String(32))
    lifetime_value_cents: Mapped[int] = mapped_column(Integer, default=0)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Conversation(IdMixin, TenantMixin, Base):
    __tablename__ = "conversations"
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id"))
    channel: Mapped[str] = mapped_column(String(8))  # voice|sms|email|chat|lead
    status: Mapped[str] = mapped_column(String(8), default="open")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    assigned_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    config_version: Mapped[str | None] = mapped_column(String(64))


class Interaction(TenantMixin, Base):
    """Partitioned monthly by occurred_at; PK includes the partition key."""

    __tablename__ = "interactions"
    __table_args__ = (
        PrimaryKeyConstraint("id", "occurred_at"),
        {"postgresql_partition_by": "RANGE (occurred_at)"},
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid7)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    channel: Mapped[str] = mapped_column(String(8))
    direction: Mapped[str] = mapped_column(String(8))
    content: Mapped[dict[str, Any]] = mapped_column(JSONB)
    provider_ref: Mapped[str | None] = mapped_column(String(100))


class Job(IdMixin, TenantMixin, Base):
    __tablename__ = "jobs"
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id"))
    job_type: Mapped[str] = mapped_column(String(64))
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    urgency: Mapped[str] = mapped_column(String(8))  # safety|urgent|routine
    status: Mapped[str] = mapped_column(String(16), default="new")
    address: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    geo: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    window_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    technician_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("technicians.id"))
    source_conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id")
    )
    source: Mapped[str] = mapped_column(String(8))  # call|chat|sms|lead|manual|crm
    needs_confirmation: Mapped[bool] = mapped_column(Boolean, default=False)
    estimated_value_cents: Mapped[int | None] = mapped_column(Integer)
    invoiced_value_cents: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Callback(IdMixin, TenantMixin, Base):
    __tablename__ = "callbacks"
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id"))
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id")
    )
    reason: Mapped[str] = mapped_column(Text)
    urgency: Mapped[str] = mapped_column(String(8))
    preferred_time_text: Mapped[str | None] = mapped_column(String(200))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="open")
    assigned_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
