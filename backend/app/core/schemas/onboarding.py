"""Onboarding + billing I/O models (BUILD_SPEC 12.4, 13)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class SignupIn(BaseModel):
    company_name: str = Field(min_length=2, max_length=200)
    owner_name: str = Field(min_length=1, max_length=200)
    owner_email: str | None = Field(default=None, max_length=320)
    business_phone: str | None = Field(default=None, max_length=30)
    # The owner's cell: emergencies are transferred here when no technician is on call.
    owner_phone: str | None = Field(default=None, max_length=30)
    business_shape: Literal["solo", "team"] = "team"
    timezone: str = "America/Chicago"
    languages: list[Literal["en", "es"]] = ["en"]


class SignupOut(BaseModel):
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    token: str | None = None  # dev signup only: a dev session token


class ChecklistItem(BaseModel):
    step: str
    label: str
    blocking: bool
    status: str
    note: str | None = None
    attempts: int = 0
    error: str | None = None


class CarrierOut(BaseModel):
    key: str
    name: str


class ForwardingOut(BaseModel):
    carrier: str
    name: str
    kind: Literal["codes", "settings"]
    all: str | None = None
    no_answer: str | None = None
    busy: str | None = None
    unreachable: str | None = None
    cancel_all: str | None = None
    cancel_conditional: str | None = None
    steps: str | None = None


class OnboardingOut(BaseModel):
    tenant_status: str
    billing_status: str
    trial_ends_at: datetime | None = None
    completed: list[str]
    wizard_steps: list[str]
    business_phone: str | None = None
    area_codes: list[int]
    carrier: str | None = None
    number: str | None = None
    a2p_status: str | None = None
    forwarding: ForwardingOut | None = None
    carriers: list[CarrierOut]
    checklist: list[ChecklistItem]
    live: bool


class WizardStepIn(BaseModel):
    data: dict[str, Any] = {}


class PlanInfo(BaseModel):
    code: str
    name: str
    included_minutes: int
    features: dict[str, Any]
    limits: dict[str, Any]


class CheckoutIn(BaseModel):
    plan_code: str


class UrlOut(BaseModel):
    url: str
