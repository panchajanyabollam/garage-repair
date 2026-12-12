from __future__ import annotations

from datetime import date, datetime, time
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field

Urgency = Literal["safety", "urgent", "routine"]


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


# --- settings / hours ---
class SettingsPatch(In):
    settings: dict[str, Any] = {}
    policies: dict[str, Any] = {}
    business_shape: Literal["solo", "team"] | None = None
    timezone: str | None = Field(default=None, max_length=64)  # IANA name, e.g. America/Chicago


class HoursItem(In):
    weekday: int = Field(ge=0, le=6)
    open_time: time
    close_time: time


class HoursOut(Out):
    weekday: int
    open_time: time
    close_time: time


class HolidayIn(In):
    date: date
    label: str = Field(max_length=100)


class HolidayOut(Out):
    id: UUID
    date: date
    label: str


# --- people ---
class UserIn(In):
    name: str
    email: str | None = None
    phone: str | None = None
    role: Literal["owner", "office", "technician"]
    locale: str = "en"
    notify_prefs: dict[str, Any] = {}


class UserPatch(In):
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    role: Literal["owner", "office", "technician"] | None = None
    locale: str | None = None
    notify_prefs: dict[str, Any] | None = None


class UserOut(Out):
    id: UUID
    name: str
    email: str | None
    phone: str | None
    role: str
    locale: str


class TechnicianIn(In):
    name: str
    phone: str
    user_id: UUID | None = None
    skills: list[str] = []
    active: bool = True
    color: str | None = None


class TechnicianPatch(In):
    name: str | None = None
    phone: str | None = None
    skills: list[str] | None = None
    active: bool | None = None
    color: str | None = None


class TechnicianOut(Out):
    id: UUID
    name: str
    phone: str
    skills: list[str]
    active: bool
    color: str | None


class OncallShiftIn(In):
    technician_id: UUID
    starts_at: datetime
    ends_at: datetime
    priority: int = Field(default=1, ge=1, le=10)


class OncallShiftOut(Out):
    id: UUID
    technician_id: UUID
    starts_at: datetime
    ends_at: datetime
    priority: int


class OncallToggleIn(In):
    technician_id: UUID
    on: bool
    note: str | None = None


class OncallCurrentOut(BaseModel):
    ring_list: list[TechnicianOut]


# --- contacts / conversations / calls / callbacks ---
class ContactIn(In):
    phone: str
    name: str | None = None
    email: str | None = None
    address: dict[str, Any] | None = None
    language: str | None = None
    source: str | None = None


class ContactPatch(In):
    name: str | None = None
    language: str | None = None
    tags: list[str] | None = None
    sms_opt_in: bool | None = None
    marketing_opt_in: bool | None = None


class ContactOut(Out):
    id: UUID
    name: str | None
    phones: list[str]
    emails: list[str]
    addresses: list[Any]
    language: str | None
    tags: list[str]
    sms_opt_in: bool


class ConversationIn(In):
    channel: Literal["voice", "sms", "email", "chat", "lead"]
    contact_id: UUID | None = None


class ConversationOut(Out):
    id: UUID
    channel: str
    status: str
    contact_id: UUID | None
    started_at: datetime
    last_activity_at: datetime
    config_version: str | None


class InteractionIn(In):
    direction: Literal["inbound", "outbound"]
    content: dict[str, Any]
    provider_ref: str | None = None


class InteractionOut(Out):
    id: UUID
    conversation_id: UUID
    channel: str
    direction: str
    content: dict[str, Any]
    occurred_at: datetime


class CallIn(In):
    provider_call_id: str
    direction: Literal["inbound", "outbound"]
    from_e164: str | None = None
    to_e164: str | None = None
    conversation_id: UUID | None = None
    contact_id: UUID | None = None
    started_at: datetime | None = None
    language: str | None = None
    config_version: str | None = None


class CallPatch(In):
    ended_at: datetime | None = None
    duration_s: int | None = None
    disconnect_reason: str | None = None
    language: str | None = None
    triage_level: Urgency | None = None
    outcome: (
        Literal[
            "booked", "callback", "transferred", "transfer_failed", "info", "voicemail", "spam", "abandoned"
        ]
        | None
    ) = None
    summary: str | None = None
    transcript: list[Any] | None = None
    sentiment: str | None = None
    latency_p50_ms: int | None = None
    latency_p95_ms: int | None = None
    flags: dict[str, Any] | None = None


class CallOut(Out):
    id: UUID
    provider_call_id: str
    direction: str
    from_e164: str | None
    to_e164: str | None
    started_at: datetime | None
    ended_at: datetime | None
    duration_s: int | None
    language: str | None
    triage_level: str | None
    outcome: str | None
    summary: str | None
    transcript: list[Any]
    conversation_id: UUID | None
    contact_id: UUID | None
    sentiment: str | None = None
    cost_cents: int | None = None
    recording_s3_key: str | None = Field(default=None, exclude=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_recording(self) -> bool:
        return bool(self.recording_s3_key)


class CallbackIn(In):
    phone: str
    reason: str
    urgency: Urgency = "routine"
    customer_name: str | None = None
    preferred_time_text: str | None = None
    due_at: datetime | None = None
    conversation_id: UUID | None = None
    language: str | None = None


class CallbackPatch(In):
    status: Literal["open", "done", "cancelled"] | None = None
    assigned_user_id: UUID | None = None
    due_at: datetime | None = None


class CallbackOut(Out):
    id: UUID
    contact_id: UUID | None
    reason: str
    urgency: str
    preferred_time_text: str | None
    due_at: datetime | None
    status: str
    created_at: datetime


# --- jobs / availability / bookings ---
class WindowOut(BaseModel):
    window_start: datetime
    window_end: datetime
    label: str
    hold_token: str | None


class AvailabilityOut(BaseModel):
    windows: list[WindowOut]
    note: str = ""


class BookingIn(In):
    customer_name: str
    phone: str
    address: dict[str, Any]
    problem_description: str
    job_type: str
    urgency: Urgency
    window_start: datetime
    hold_token: str | None = None
    attributes: dict[str, Any] = {}
    source: Literal["call", "chat", "sms", "lead", "manual", "crm"] = "call"
    conversation_id: UUID | None = None
    email: str | None = None
    language: str | None = None


class RescheduleIn(In):
    window_start: datetime
    hold_token: str | None = None


class JobPatch(In):
    status: Literal["scheduled", "dispatched", "in_progress", "completed", "no_show"] | None = None
    technician_id: UUID | None = None
    notes: str | None = None
    invoiced_value_cents: int | None = Field(default=None, ge=0)
    attributes: dict[str, Any] | None = None


class JobOut(Out):
    id: UUID
    contact_id: UUID | None
    job_type: str
    attributes: dict[str, Any]
    urgency: str
    status: str
    address: dict[str, Any] | None
    window_start: datetime | None
    window_end: datetime | None
    technician_id: UUID | None
    source: str
    needs_confirmation: bool
    estimated_value_cents: int | None
    invoiced_value_cents: int | None
    notes: str | None
    completed_at: datetime | None
    created_at: datetime
