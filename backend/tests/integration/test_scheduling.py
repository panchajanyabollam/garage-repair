"""Scheduling acceptance (phase 2): capacity, lead time, holidays, holds, concurrency."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.db.session import tenant_session
from app.core.models import BookingSlot, BusinessHours, Holiday, Job, OutboxEvent
from app.core.services import scheduling
from app.core.services.errors import HoldInvalid, Invalid, NotBookable, SlotTaken
from app.core.services.holds import MemoryHoldStore, RedisHoldStore
from app.core.services.tenants import create_tenant, get_effective_config

pytestmark = pytest.mark.integration
TZ = ZoneInfo("America/Chicago")
NOW = datetime(2027, 1, 4, 6, 0, tzinfo=TZ)  # Monday 06:00 local
MON_10 = datetime(2027, 1, 4, 10, 0, tzinfo=TZ).astimezone(UTC)


@pytest.fixture
async def big_engine(live_settings):
    engine = create_async_engine(live_settings.DATABASE_URL, pool_size=25, max_overflow=5)
    yield engine
    await engine.dispose()


@pytest.fixture
async def tenant(app_engine):
    """Team tenant, capacity 2, Mon-Fri 07-18, holiday on Wed 2027-01-06."""
    tid = uuid.uuid4()
    async with tenant_session(tid, app_engine) as db:
        await create_tenant(
            db,
            tenant_id=tid,
            name="Sched Co",
            slug=f"sc-{tid.hex}",
            business_shape="team",
            settings={"scheduling": {"crew_capacity": 2}},
        )
        for wd in range(5):
            db.add(BusinessHours(tenant_id=tid, weekday=wd, open_time=time(7), close_time=time(18)))
        db.add(Holiday(tenant_id=tid, date=date(2027, 1, 6), label="Company day"))
    return tid


def booking_args(window_start, token=None, phone="+15550001111"):
    return dict(
        customer_name="Maria Lopez",
        phone=phone,
        address={"line1": "12 Oak St"},
        problem_description="opener dead",
        job_type="opener_repair",
        urgency="routine",
        window_start=window_start,
        hold_token=token,
        now=NOW,
    )


async def test_availability_respects_lead_time_capacity_and_holidays(app_engine, tenant):
    async with tenant_session(tenant, app_engine) as db:
        cfg = await get_effective_config(db, tenant)
        windows = await scheduling.availability(db, cfg, None, now=NOW, limit=50)
    starts = [w.start.astimezone(TZ) for w in windows]
    assert starts[0] == datetime(2027, 1, 4, 8, 0, tzinfo=TZ)  # 06:00 + 1 h lead time -> 08:00 window ok
    assert all(s.date() != date(2027, 1, 6) for s in starts)  # holiday
    assert all(s.weekday() < 5 for s in starts)  # no weekends
    assert all(w.free_units == 2 for w in windows)

    later = NOW.replace(hour=7, minute=30)
    async with tenant_session(tenant, app_engine) as db:
        windows = await scheduling.availability(db, cfg, None, now=later, limit=1)
    assert windows[0].start.astimezone(TZ).hour == 10  # 08:00 window is inside the lead time now


async def test_capacity_two_then_full(app_engine, tenant):
    async with tenant_session(tenant, app_engine) as db:
        cfg = await get_effective_config(db, tenant)
        await scheduling.create_booking(db, cfg, None, **booking_args(MON_10))
        await scheduling.create_booking(db, cfg, None, **booking_args(MON_10, phone="+15550002222"))
    with pytest.raises(SlotTaken):
        async with tenant_session(tenant, app_engine) as db:
            await scheduling.create_booking(db, cfg, None, **booking_args(MON_10, phone="+15550003333"))
    async with tenant_session(tenant, app_engine) as db:
        windows = await scheduling.availability(db, cfg, None, now=NOW, limit=50)
        assert MON_10 not in [w.start for w in windows]
        events = (await db.scalars(select(OutboxEvent.type))).all()
        assert events.count("booking.created") == 2


async def test_safety_and_bad_windows_are_not_bookable(app_engine, tenant):
    async with tenant_session(tenant, app_engine) as db:
        cfg = await get_effective_config(db, tenant)
        with pytest.raises(NotBookable):
            await scheduling.availability(db, cfg, None, urgency="safety", now=NOW)
        with pytest.raises(Invalid):  # holiday
            await scheduling.create_booking(
                db, cfg, None, **booking_args(datetime(2027, 1, 6, 10, tzinfo=TZ).astimezone(UTC))
            )
        with pytest.raises(Invalid):  # attributes fail the pack's JSON schema
            await scheduling.create_booking(
                db, cfg, None, **{**booking_args(MON_10), "attributes": {"door_size": "huge"}}
            )


async def test_urgent_only_offers_same_or_next_day(app_engine, tenant):
    async with tenant_session(tenant, app_engine) as db:
        cfg = await get_effective_config(db, tenant)
        windows = await scheduling.availability(db, cfg, None, urgency="urgent", now=NOW, limit=50)
    assert {w.start.astimezone(TZ).date() for w in windows} == {date(2027, 1, 4), date(2027, 1, 5)}


async def test_cancel_frees_the_slot_and_reschedule_moves_it(app_engine, tenant):
    async with tenant_session(tenant, app_engine) as db:
        cfg = await get_effective_config(db, tenant)
        a = await scheduling.create_booking(db, cfg, None, **booking_args(MON_10))
        b = await scheduling.create_booking(db, cfg, None, **booking_args(MON_10, phone="+15550002222"))
        await scheduling.cancel_booking(db, cfg, a.id)
        later = datetime(2027, 1, 5, 12, tzinfo=TZ).astimezone(UTC)
        await scheduling.reschedule_booking(db, cfg, None, b.id, window_start=later, hold_token=None, now=NOW)
        assert (
            await db.scalar(
                select(func.count()).select_from(BookingSlot).where(BookingSlot.window_start == MON_10)
            )
            == 0
        )
        assert (await db.get(Job, b.id)).window_start == later


async def test_hold_token_required_when_holds_enabled(app_engine, tenant):
    holds = MemoryHoldStore()
    async with tenant_session(tenant, app_engine) as db:
        cfg = await get_effective_config(db, tenant)
        with pytest.raises(HoldInvalid):
            await scheduling.create_booking(db, cfg, holds, **booking_args(MON_10, token="made-up"))
        [w] = [
            w for w in await scheduling.availability(db, cfg, holds, now=NOW, limit=50) if w.start == MON_10
        ]
        job = await scheduling.create_booking(db, cfg, holds, **booking_args(MON_10, token=w.hold_token))
        assert job.status == "scheduled"
        assert not await holds.is_valid(tenant, MON_10, w.hold_token)  # released on use


async def test_20_parallel_bookings_capacity_2_exactly_2_succeed_db_guard(big_engine, tenant):
    async with tenant_session(tenant, big_engine) as db:
        cfg = await get_effective_config(db, tenant)

    async def attempt(i: int) -> str:
        try:
            async with tenant_session(tenant, big_engine) as db:
                await scheduling.create_booking(
                    db, cfg, None, **booking_args(MON_10, phone=f"+1555100{i:04d}")
                )
            return "ok"
        except SlotTaken:
            return "taken"

    results = await asyncio.gather(*(attempt(i) for i in range(20)))
    assert results.count("ok") == 2 and results.count("taken") == 18
    async with tenant_session(tenant, big_engine) as db:
        assert await db.scalar(select(func.count()).select_from(BookingSlot)) == 2
        assert await db.scalar(select(func.count()).select_from(Job)) == 2


async def test_20_parallel_callers_with_redis_holds_exactly_2_succeed(big_engine, tenant, live_settings):
    holds = RedisHoldStore(live_settings.REDIS_URL)
    async with tenant_session(tenant, big_engine) as db:
        cfg = await get_effective_config(db, tenant)

    async def caller(i: int) -> str:
        async with tenant_session(tenant, big_engine) as db:
            windows = await scheduling.availability(db, cfg, holds, now=NOW, limit=50)
        token = next((w.hold_token for w in windows if w.start == MON_10), None)
        try:
            async with tenant_session(tenant, big_engine) as db:
                await scheduling.create_booking(
                    db, cfg, holds, **booking_args(MON_10, token, f"+1555200{i:04d}")
                )
            return "ok"
        except (HoldInvalid, SlotTaken):
            return "refused"

    results = await asyncio.gather(*(caller(i) for i in range(20)))
    assert results.count("ok") == 2
    async with tenant_session(tenant, big_engine) as db:
        assert await db.scalar(select(func.count()).select_from(BookingSlot)) == 2


async def test_redis_holds_are_atomic(live_settings):
    holds = RedisHoldStore(live_settings.REDIS_URL)
    tid, ws = uuid.uuid4(), datetime(2027, 1, 4, 16, tzinfo=UTC)
    tokens = await asyncio.gather(*(holds.try_hold(tid, ws, free_units=2, ttl_s=60) for _ in range(20)))
    assert sum(t is not None for t in tokens) == 2
    assert await holds.active_count(tid, ws) == 2
