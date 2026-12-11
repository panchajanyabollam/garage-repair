"""API I/O models for tenants and config."""

from __future__ import annotations

import uuid

from pydantic import BaseModel

from app.core.config.effective import EffectiveConfig


class TenantOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    status: str
    timezone: str
    languages: list[str]
    business_shape: str
    vertical_pack_key: str
    pack_version: int


class EffectiveConfigOut(BaseModel):
    config_version: str
    config: EffectiveConfig
