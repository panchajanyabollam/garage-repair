"""Scheduling rules (spec 6.1). Built-in availability: slot windows x crew capacity, inside business hours,
minus holidays, lead time, max days ahead, booked slots and live holds.

Times: tenant-local for windows and hours; everything stored and returned in UTC (ISO 8601 with offset).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from jsonschema import Draft202012Validator
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config.effective import EffectiveConfig
from app.core.events.outbox import emit
from app.core.events.types import EventType
from app.core.models import BookingSlot, BusinessHours, Holiday, Job
from app.core.services.contacts import upsert_contact
from app.core.services.errors import HoldInvalid, Invalid, NotBookable, NotFound, SlotTaken
from app.core.services.holds import HoldStore

URGENT_HORIZON_DAYS = 2  # urgent: same or next day


@dataclass(frozen=True)
class OfferedWindow:
    start: datetime  # UTC
    end: datetime  # UTC
    label: str
    free_units: int
    hold_token: str | None


def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


_ES_DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
_ES_MONTHS = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]  # fmt: skip


def window_label(start: datetime, end: datetime, tz: ZoneInfo, lang: str = "en") -> str:
    """Human label for a window in the tenant's timezone, e.g. "Tuesday March 3, 8 AM to 10 AM"."""
    a, b = start.astimezone(tz), end.astimezone(tz)
    if lang == "es":

        def h(d: datetime) -> str:
            return d.strftime("%H:%M")

        return f"{_ES_DAYS[a.weekday()]} {a.day} de {_ES_MONTHS[a.month - 1]}, de {h(a)} a {h(b)}"

    def t(d: datetime) -> str:
        return d.strftime("%I:%M %p").lstrip("0").replace(":00", "")

    return f"{a.strftime('%A %B')} {a.day}, {t(a)} to {t(b)}"


@dataclass(frozen=True)
class Calendar:
    """Everything the window math needs, loaded once per request."""

    tz: ZoneInfo
    hours: dict[int, tuple[time, time]]  # weekday -> (open, close)
    holidays: frozenset[date]
    slot_windows: list[tuple[time, time]]
    capacity: int
    lead_time: timedelta
    max_days_ahead: int

    def windows_for_day(self, day: date) -> list[tuple[datetime, datetime]]:
        if day in self.holidays or day.weekday() not in self.hours:
            return []
        open_, close = self.hours[day.weekday()]
        out = []
        for a, b in self.slot_windows:
            if a >= open_ and b <= close:
                start = datetime.combine(day, a, self.tz).astimezone(UTC)
                end = datetime.combine(day, b, self.tz).astimezone(UTC)
                out.append((start, end))
        return out

    def is_bookable_start(self, start: datetime, now: datetime) -> tuple[datetime, datetime] | None:
        local_day = start.astimezone(self.tz).date()
        if local_day > now.astimezone(self.tz).date() + timedelta(days=self.max_days_ahead):
            return None
        if start < now + self.lead_time:
            return None
        return next(((s, e) for s, e in self.windows_for_day(local_day) if s == start), None)

    def is_open(self, at: datetime) -> bool:
        local = at.astimezone(self.tz)
        span = self.hours.get(local.weekday())
        if span is None or local.date() in self.holidays:
            return False
        return span[0] <= local.time() < span[1]


# Starting hours for a new company (Mon-Fri 8-6, Sat 8-12) until the owner sets their own. A company with
# no hours at all would be "closed" forever and could never be booked.
DEFAULT_HOURS: list[tuple[int, time, time]] = [(d, time(8), time(18)) for d in range(5)] + [
    (5, time(8), time(12))
]


async def load_calendar(db: AsyncSession, cfg: EffectiveConfig) -> Calendar:
    hours = {h.weekday: (h.open_time, h.close_time) for h in (await db.scalars(select(BusinessHours))).all()}
    if not hours:
        hours = {w: (o, c) for w, o, c in DEFAULT_HOURS}
    holidays = frozenset((await db.scalars(select(Holiday.date))).all())
    s = cfg.settings.scheduling
    return Calendar(
        tz=ZoneInfo(cfg.timezone),
        hours=hours,
        holidays=holidays,
        slot_windows=[(_hm(a), _hm(b)) for a, b in s.slot_windows],
        capacity=s.crew_capacity,
        lead_time=timedelta(minutes=s.lead_time_min),
        max_days_ahead=cfg.policies.booking_policy.max_days_ahead,
    )


async def booked_counts(db: AsyncSession, starts: list[datetime]) -> dict[datetime, int]:
    if not starts:
        return {}
    rows = await db.execute(
        select(BookingSlot.window_start, func.count())
        .where(BookingSlot.window_start.in_(starts))
        .group_by(BookingSlot.window_start)
    )
    return {ws: n for ws, n in rows.all()}


def _check_bookable(cfg: EffectiveConfig, urgency: str) -> None:
    if urgency == "safety":
        raise NotBookable("safety emergency: transfer to on-call, do not book")
    if not cfg.policies.booking_policy.allow_booking:
        raise NotBookable("this company takes callbacks only; schedule a callback")


async def availability(
    db: AsyncSession,
    cfg: EffectiveConfig,
    holds: HoldStore | None,
    *,
    urgency: str = "routine",
    now: datetime | None = None,
    preferred_date: date | None = None,
    limit: int = 4,
) -> list[OfferedWindow]:
    _check_bookable(cfg, urgency)
    now = now or datetime.now(UTC)
    cal = await load_calendar(db, cfg)
    today = now.astimezone(cal.tz).date()
    first = max(preferred_date or today, today)
    last = today + timedelta(days=URGENT_HORIZON_DAYS - 1 if urgency == "urgent" else cal.max_days_ahead)
    candidates: list[tuple[datetime, datetime]] = []
    day = first
    while day <= last:
        candidates += [(s, e) for s, e in cal.windows_for_day(day) if s >= now + cal.lead_time]
        day += timedelta(days=1)
    booked = await booked_counts(db, [s for s, _ in candidates])
    out: list[OfferedWindow] = []
    for start, end in candidates:
        free = cal.capacity - booked.get(start, 0)
        if free <= 0:
            continue
        token = None
        if holds is not None:
            token = await holds.try_hold(cfg.tenant_id, start, free, cfg.settings.scheduling.hold_ttl_s)
            if token is None:  # every free unit is held by another caller right now
                continue
        out.append(OfferedWindow(start, end, window_label(start, end, cal.tz), free, token))
        if len(out) >= limit:
            break
    return out


def validate_attributes(cfg: EffectiveConfig, job_type: str, attributes: dict[str, Any]) -> None:
    errors = sorted(
        Draft202012Validator(cfg.pack.attributes_schema(job_type)).iter_errors(attributes), key=str
    )
    if errors:
        raise Invalid(f"attributes invalid for {job_type}: {errors[0].message}")


async def _claim_slot(
    db: AsyncSession, cfg: EffectiveConfig, job: Job, start: datetime, capacity: int
) -> None:
    for slot_no in range(1, capacity + 1):
        claimed = await db.scalar(
            insert(BookingSlot)
            .values(
                id=uuid.uuid4(), tenant_id=cfg.tenant_id, window_start=start, slot_no=slot_no, job_id=job.id
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "window_start", "slot_no"])
            .returning(BookingSlot.id)
        )
        if claimed is not None:
            return
    raise SlotTaken("that window was just taken; offer another one")


async def create_booking(
    db: AsyncSession,
    cfg: EffectiveConfig,
    holds: HoldStore | None,
    *,
    customer_name: str,
    phone: str,
    address: dict[str, Any],
    problem_description: str,
    job_type: str,
    urgency: str,
    window_start: datetime,
    hold_token: str | None,
    attributes: dict[str, Any] | None = None,
    source: str = "call",
    conversation_id: uuid.UUID | None = None,
    email: str | None = None,
    language: str | None = None,
    now: datetime | None = None,
) -> Job:
    _check_bookable(cfg, urgency)
    now = now or datetime.now(UTC)
    if job_type not in cfg.pack.job_codes:
        job_type = "other"
    attributes = attributes or {}
    validate_attributes(cfg, job_type, attributes)
    cal = await load_calendar(db, cfg)
    window_start = window_start.astimezone(UTC)
    window = cal.is_bookable_start(window_start, now)
    if window is None:
        raise Invalid("window_start is not an offered window; call check_availability again")
    if holds is not None and not (
        hold_token and await holds.is_valid(cfg.tenant_id, window_start, hold_token)
    ):
        raise HoldInvalid("hold expired or missing; call check_availability again")

    contact = await upsert_contact(
        db,
        cfg.tenant_id,
        phone=phone,
        name=customer_name,
        email=email,
        address=address,
        language=language,
        source=source,
    )
    job = Job(
        tenant_id=cfg.tenant_id,
        contact_id=contact.id,
        job_type=job_type,
        attributes=attributes,
        urgency=urgency,
        status="scheduled",
        address=address,
        window_start=window[0],
        window_end=window[1],
        source_conversation_id=conversation_id,
        source=source,
        needs_confirmation=cfg.policies.booking_policy.require_confirmation,
        estimated_value_cents=cfg.job_value_cents(job_type),
        notes=problem_description,
    )
    db.add(job)
    await db.flush()
    await _claim_slot(db, cfg, job, window[0], cal.capacity)
    await emit(
        db,
        cfg.tenant_id,
        EventType.BOOKING_CREATED,
        {
            "job_id": str(job.id),
            "contact_id": str(contact.id),
            "window_start": window[0].isoformat(),
            "window_end": window[1].isoformat(),
            "job_type": job_type,
            "urgency": urgency,
            "source": source,
        },
    )
    if holds is not None and hold_token:
        await holds.release(cfg.tenant_id, window_start, hold_token)
    return job


async def cancel_booking(db: AsyncSession, cfg: EffectiveConfig, job_id: uuid.UUID, reason: str = "") -> Job:
    job = await db.get(Job, job_id)
    if job is None:
        raise NotFound("job not found")
    if job.status in ("cancelled", "completed"):
        raise Invalid(f"job is already {job.status}")
    job.status = "cancelled"
    await db.execute(delete(BookingSlot).where(BookingSlot.job_id == job.id))
    await emit(db, cfg.tenant_id, EventType.BOOKING_CANCELLED, {"job_id": str(job.id), "reason": reason})
    return job


async def reschedule_booking(
    db: AsyncSession,
    cfg: EffectiveConfig,
    holds: HoldStore | None,
    job_id: uuid.UUID,
    *,
    window_start: datetime,
    hold_token: str | None,
    now: datetime | None = None,
) -> Job:
    now = now or datetime.now(UTC)
    job = await db.get(Job, job_id)
    if job is None:
        raise NotFound("job not found")
    if job.status not in ("new", "scheduled", "dispatched"):
        raise Invalid(f"job is {job.status}; cannot reschedule")
    cal = await load_calendar(db, cfg)
    window_start = window_start.astimezone(UTC)
    window = cal.is_bookable_start(window_start, now)
    if window is None:
        raise Invalid("window_start is not an offered window; call check_availability again")
    if holds is not None and not (
        hold_token and await holds.is_valid(cfg.tenant_id, window_start, hold_token)
    ):
        raise HoldInvalid("hold expired or missing; call check_availability again")
    await db.execute(delete(BookingSlot).where(BookingSlot.job_id == job.id))
    job.window_start, job.window_end, job.status = window[0], window[1], "scheduled"
    await db.flush()
    await _claim_slot(db, cfg, job, window[0], cal.capacity)
    await emit(
        db,
        cfg.tenant_id,
        EventType.BOOKING_UPDATED,
        {
            "job_id": str(job.id),
            "window_start": window[0].isoformat(),
            "window_end": window[1].isoformat(),
        },
    )
    if holds is not None and hold_token:
        await holds.release(cfg.tenant_id, window_start, hold_token)
    return job
