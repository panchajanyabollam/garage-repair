"""Booking capacity guard and API idempotency (phase 2)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, SmallInteger, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import Base, IdMixin, TenantMixin


class BookingSlot(IdMixin, TenantMixin, Base):
    """One row per unit of capacity used in a window. `slot_no` runs 1..crew capacity, and the unique
    constraint is the final guard against double-booking (spec 6.1): concurrent bookings serialize on it."""

    __tablename__ = "booking_slots"
    __table_args__ = (UniqueConstraint("tenant_id", "window_start", "slot_no"),)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    slot_no: Mapped[int] = mapped_column(SmallInteger)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), unique=True
    )


class IdempotencyKey(IdMixin, TenantMixin, Base):
    """`Idempotency-Key` replay store for mutating endpoints."""

    __tablename__ = "idempotency_keys"
    __table_args__ = (UniqueConstraint("tenant_id", "key"),)
    key: Mapped[str] = mapped_column(String(200))
    request_hash: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int | None] = mapped_column(Integer)
    response: Mapped[Any | None] = mapped_column(JSONB)
