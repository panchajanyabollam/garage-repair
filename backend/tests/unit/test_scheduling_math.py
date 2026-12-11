from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.core.services.holds import MemoryHoldStore
from app.core.services.scheduling import Calendar, window_label

TZ = ZoneInfo("America/Chicago")


def cal(**kw) -> Calendar:
    base = dict(
        tz=TZ,
        hours={d: (time(7), time(18)) for d in range(5)} | {5: (time(8), time(14))},
        holidays=frozenset({date(2027, 1, 1)}),
        slot_windows=[(time(8), time(10)), (time(10), time(12)), (time(13), time(15)), (time(16), time(18))],
        capacity=2,
        lead_time=timedelta(hours=1),
        max_days_ahead=14,
    )
    return Calendar(**{**base, **kw})


def test_windows_inside_business_hours_only():
    sat = date(2027, 1, 2)  # Saturday 08:00-14:00: the 13-15 and 16-18 windows don't fit
    starts = [s.astimezone(TZ).time() for s, _ in cal().windows_for_day(sat)]
    assert starts == [time(8), time(10)]


def test_closed_days_and_holidays_have_no_windows():
    assert cal().windows_for_day(date(2027, 1, 3)) == []  # Sunday
    assert cal().windows_for_day(date(2027, 1, 1)) == []  # holiday


def test_windows_are_utc_and_respect_dst():
    winter = cal().windows_for_day(date(2027, 1, 4))[0][0]
    summer = cal().windows_for_day(date(2027, 7, 5))[0][0]
    assert winter.tzinfo == UTC and winter.hour == 14  # 08:00 CST = 14:00 UTC
    assert summer.hour == 13  # 08:00 CDT = 13:00 UTC


def test_lead_time_and_max_days_ahead():
    c = cal()
    now = datetime(2027, 1, 4, 7, 30, tzinfo=TZ)  # Monday 07:30
    eight = datetime(2027, 1, 4, 8, 0, tzinfo=TZ).astimezone(UTC)
    ten = datetime(2027, 1, 4, 10, 0, tzinfo=TZ).astimezone(UTC)
    assert c.is_bookable_start(eight, now) is None  # inside 1 h lead time
    assert c.is_bookable_start(ten, now) is not None
    far = datetime(2027, 1, 25, 10, 0, tzinfo=TZ).astimezone(UTC)  # 21 days out
    assert c.is_bookable_start(far, now) is None
    odd = datetime(2027, 1, 4, 11, 0, tzinfo=TZ).astimezone(UTC)  # not a window start
    assert c.is_bookable_start(odd, now) is None


def test_is_open():
    c = cal()
    assert c.is_open(datetime(2027, 1, 4, 9, 0, tzinfo=TZ))
    assert not c.is_open(datetime(2027, 1, 4, 19, 0, tzinfo=TZ))
    assert not c.is_open(datetime(2027, 1, 1, 9, 0, tzinfo=TZ))  # holiday
    assert not c.is_open(datetime(2027, 1, 3, 9, 0, tzinfo=TZ))  # Sunday


def test_label():
    s = datetime(2027, 1, 4, 8, 0, tzinfo=TZ)
    assert window_label(s, s + timedelta(hours=2), TZ) == "Monday January 4, 8 AM to 10 AM"


async def test_memory_holds_cap_and_expiry():
    store = MemoryHoldStore(clock=1000.0)
    tid, ws = uuid.uuid4(), datetime(2027, 1, 4, 14, tzinfo=UTC)
    a = await store.try_hold(tid, ws, free_units=2, ttl_s=300)
    b = await store.try_hold(tid, ws, free_units=2, ttl_s=300)
    assert a and b and await store.try_hold(tid, ws, free_units=2, ttl_s=300) is None
    assert await store.is_valid(tid, ws, a)
    await store.release(tid, ws, a)
    assert not await store.is_valid(tid, ws, a)
    store.clock = 1400.0  # b expired
    assert not await store.is_valid(tid, ws, b)
    assert await store.active_count(tid, ws) == 0


@pytest.mark.parametrize(
    ("raw", "e164"),
    [
        ("555 000 1111", "+15550001111"),
        ("(512) 555-0142", "+15125550142"),
        ("1-512-555-0142", "+15125550142"),
        ("+44 20 7946 0958", "+442079460958"),
    ],
)
def test_normalize_phone(raw, e164):
    from app.core.services.contacts import normalize_phone

    assert normalize_phone(raw) == e164


def test_normalize_phone_rejects_garbage():
    from app.core.services.contacts import normalize_phone
    from app.core.services.errors import Invalid

    with pytest.raises(Invalid):
        normalize_phone("call me maybe")
