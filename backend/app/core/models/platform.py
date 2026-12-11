"""Platform tables (spec 5.1). No tenant_id, no RLS. app_user may only read them."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import Base, IdMixin, TimestampMixin


class Plan(IdMixin, TimestampMixin, Base):
    __tablename__ = "plans"
    code: Mapped[str] = mapped_column(String(32), unique=True)  # tier1|tier2|tier3
    name: Mapped[str] = mapped_column(String(100))
    stripe_price_ids: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    included_minutes: Mapped[int] = mapped_column(Integer, default=0)
    features: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    limits: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class VerticalPackRow(IdMixin, TimestampMixin, Base):
    __tablename__ = "vertical_packs"
    __table_args__ = (UniqueConstraint("key", "version"),)
    key: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft|published|retired
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PlatformAdmin(TimestampMixin, Base):
    __tablename__ = "platform_admins"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    role: Mapped[str] = mapped_column(String(32), default="platform_admin")


class FeatureFlag(TimestampMixin, Base):
    __tablename__ = "feature_flags"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    default: Mapped[bool] = mapped_column(Boolean, default=False)
    description: Mapped[str | None] = mapped_column(Text)
    tenant_overrides: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
