"""Business-shape policies (spec 7.3) and tenant runtime settings, as typed data.

Solo vs team is never a code branch: it is a preset of these policies (config/business_shapes.yaml),
and a tenant can override any field.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Lang = Literal["en", "es"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TransferPolicy(_Strict):
    ring_sequence: list[Literal["oncall", "owner", "office"]] = Field(min_length=1)
    ring_timeout_s: int = Field(ge=5, le=60)
    retries: int = Field(ge=0, le=3)
    fallback: Literal["urgent_sms", "urgent_callback", "voicemail"]
    whisper_message: bool = True
    # Urgent (not safety) problems outside business hours: transfer live, take an urgent callback,
    # or book the next open window (BUILD_SPEC 8.1 "urgent+after_hours -> same as safety per policy").
    urgent_after_hours: Literal["transfer", "urgent_callback", "book_next"] = "transfer"


class AnswerPolicy(_Strict):
    mode: Literal["all", "no_answer_busy", "after_hours"]
    languages: list[Lang] = Field(min_length=1)


class BookingPolicy(_Strict):
    allow_booking: bool = True
    require_confirmation: bool = False
    quote_prices: bool = False
    max_days_ahead: int = Field(ge=1, le=90)


class NotifyPolicy(_Strict):
    call_summary: list[Literal["email", "sms", "push"]]
    urgent: list[Literal["email", "sms", "push"]] = Field(min_length=1)
    recipients: list[Literal["owner", "oncall", "office"]] = Field(min_length=1)


class CalendarPolicy(_Strict):
    source: Literal["builtin", "google", "microsoft", "crm"]
    travel_buffer_min: int = Field(ge=0, le=180)
    per_technician_calendars: bool = False


class RecordingPolicy(_Strict):
    record: bool = True
    disclosure: Literal["always", "never", "auto_by_state"] = "auto_by_state"
    retention_days: int = Field(ge=1, le=3650)


class ViewPolicy(_Strict):
    """Which dashboard views the shape uses (combined mobile view for solo, separate office/tech for team)."""

    layout: Literal["combined_mobile", "office_and_tech"]


class Policies(_Strict):
    transfer_policy: TransferPolicy
    answer_policy: AnswerPolicy
    booking_policy: BookingPolicy
    notify_policy: NotifyPolicy
    calendar_policy: CalendarPolicy
    recording_policy: RecordingPolicy
    view_policy: ViewPolicy


class SchedulingSettings(_Strict):
    """Built-in scheduler inputs (from the prototype's slot-window logic)."""

    slot_windows: list[tuple[str, str]] = Field(min_length=1)  # local "HH:MM" pairs
    crew_capacity: int = Field(ge=1, le=100)
    lead_time_min: int = Field(ge=0, le=24 * 60)
    hold_ttl_s: int = Field(ge=30, le=1800)


class VoiceSettings(_Strict):
    """Retell agent tuning (BUILD_SPEC 9.1). `voice_id` None = platform default for the main language."""

    voice_id: str | None = None
    responsiveness: float = Field(default=1.0, ge=0, le=1)
    interruption_sensitivity: float = Field(default=0.8, ge=0, le=1)
    enable_backchannel: bool = True
    ambient_sound: (
        Literal[
            "coffee-shop",
            "convention-hall",
            "summer-outdoor",
            "mountain-outdoor",
            "static-noise",
            "call-center",
        ]
        | None
    ) = None
    end_call_after_silence_ms: int = Field(default=30_000, ge=10_000, le=600_000)
    max_call_duration_ms: int = Field(default=1_200_000, ge=60_000, le=7_200_000)
    reminder_trigger_ms: int = Field(default=8_000, ge=1_000, le=60_000)
    reminder_max_count: int = Field(default=2, ge=0, le=5)


class TenantSettingsModel(_Strict):
    """Tenant runtime settings (non-policy). `pack_overrides` may replace tenant-facing pack text."""

    agent_name: str | None = None  # defaults to the pack persona name
    voice: VoiceSettings = VoiceSettings()
    scheduling: SchedulingSettings
    job_values_cents: dict[str, int] = {}  # per job type, overrides pack typical_value_cents
    pack_overrides: dict[str, object] = {}


PACK_OVERRIDABLE_KEYS = frozenset(
    {"greeting", "persona", "faq", "catalog", "followup_templates", "review_templates", "report_labels"}
)
