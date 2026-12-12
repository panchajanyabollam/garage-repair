"""Telephony and voice (spec 5.3). Retell only."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, SmallInteger, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import Base, IdMixin, TenantMixin


class PhoneNumber(IdMixin, TenantMixin, Base):
    __tablename__ = "phone_numbers"
    # A live number routes to exactly one tenant. Released rows stay as history, so a number can move
    # to another company (unassign -> adopt) and back.
    __table_args__ = (
        Index(
            "uq_phone_numbers_e164_live", "e164", unique=True, postgresql_where=text("status <> 'released'")
        ),
    )
    e164: Mapped[str] = mapped_column(String(20))
    provider: Mapped[str] = mapped_column(String(16), default="retell")
    retell_number_id: Mapped[str | None] = mapped_column(String(64))
    inbound_agent_id: Mapped[str | None] = mapped_column(String(64))
    fallback_agent_id: Mapped[str | None] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(16), default="main")  # main|tracking|sms
    forwarding_mode: Mapped[str] = mapped_column(String(16), default="all")  # all|no_answer_busy|after_hours
    status: Mapped[str] = mapped_column(String(16), default="pending")
    a2p_status: Mapped[str | None] = mapped_column(String(16))


class RetellAgent(IdMixin, TenantMixin, Base):
    __tablename__ = "retell_agents"
    language: Mapped[str] = mapped_column(String(8))  # en|es|multi|fallback
    retell_agent_id: Mapped[str | None] = mapped_column(String(64))
    retell_llm_id: Mapped[str | None] = mapped_column(String(64))  # fallback agent's Retell-hosted LLM
    voice_id: Mapped[str | None] = mapped_column(String(64))
    config_version: Mapped[str | None] = mapped_column(String(64))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Call(IdMixin, TenantMixin, Base):
    __tablename__ = "calls"
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("conversations.id")
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contacts.id"))
    provider_call_id: Mapped[str] = mapped_column(String(100), unique=True)
    direction: Mapped[str] = mapped_column(String(8))  # inbound|outbound
    from_e164: Mapped[str | None] = mapped_column(String(20))
    to_e164: Mapped[str | None] = mapped_column(String(20))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_s: Mapped[int | None] = mapped_column(Integer)
    disconnect_reason: Mapped[str | None] = mapped_column(String(64))
    language: Mapped[str | None] = mapped_column(String(8))
    triage_level: Mapped[str | None] = mapped_column(String(16))
    outcome: Mapped[str | None] = mapped_column(String(16))
    summary: Mapped[str | None] = mapped_column(Text)
    transcript: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    recording_s3_key: Mapped[str | None] = mapped_column(String(300))
    sentiment: Mapped[str | None] = mapped_column(String(16))
    config_version: Mapped[str | None] = mapped_column(String(64))
    latency_p50_ms: Mapped[int | None] = mapped_column(Integer)
    latency_p95_ms: Mapped[int | None] = mapped_column(Integer)
    cost_cents: Mapped[int | None] = mapped_column(Integer)
    flags: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Transfer(IdMixin, TenantMixin, Base):
    __tablename__ = "transfers"
    call_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("calls.id"))
    technician_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("technicians.id"))
    target_e164: Mapped[str] = mapped_column(String(20))
    attempt: Mapped[int] = mapped_column(SmallInteger, default=1)
    status: Mapped[str] = mapped_column(String(16))  # ringing|bridged|no_answer|failed
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Voicemail(IdMixin, TenantMixin, Base):
    __tablename__ = "voicemails"
    call_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("calls.id"))
    recording_s3_key: Mapped[str | None] = mapped_column(String(300))
    transcript: Mapped[str | None] = mapped_column(Text)
