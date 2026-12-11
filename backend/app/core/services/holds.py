"""Booking holds (spec 6.1): `check_availability` reserves a unit of capacity for a few minutes and returns a
token; `create_booking` must present it. Holds live in Redis (sorted set per window, score = expiry) so
concurrent calls don't offer the same last slot twice. The DB slot table is the final guard regardless."""

from __future__ import annotations

import secrets
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


class HoldStore(Protocol):
    async def try_hold(
        self, tenant_id: uuid.UUID, window_start: datetime, free_units: int, ttl_s: int
    ) -> str | None: ...
    async def active_count(self, tenant_id: uuid.UUID, window_start: datetime) -> int: ...
    async def is_valid(self, tenant_id: uuid.UUID, window_start: datetime, token: str) -> bool: ...
    async def release(self, tenant_id: uuid.UUID, window_start: datetime, token: str) -> None: ...


def _key(tenant_id: uuid.UUID, window_start: datetime) -> str:
    return f"holds:{tenant_id}:{int(window_start.timestamp())}"


# Atomic: drop expired holds, then add one only if active holds < free units (booked units already removed).
_TRY_HOLD_LUA = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
local active = redis.call('ZCARD', KEYS[1])
if active >= tonumber(ARGV[3]) then return 0 end
redis.call('ZADD', KEYS[1], ARGV[2], ARGV[4])
redis.call('EXPIRE', KEYS[1], ARGV[5])
return 1
"""


class RedisHoldStore:
    def __init__(self, url: str) -> None:
        from redis.asyncio import Redis

        self._redis = Redis.from_url(url, decode_responses=True)
        self._script = self._redis.register_script(_TRY_HOLD_LUA)

    async def try_hold(
        self, tenant_id: uuid.UUID, window_start: datetime, free_units: int, ttl_s: int
    ) -> str | None:
        now = time.time()
        token = secrets.token_urlsafe(16)
        ok = await self._script(
            keys=[_key(tenant_id, window_start)],
            args=[now, now + ttl_s, free_units, token, ttl_s + 60],
        )
        return token if ok else None

    async def active_count(self, tenant_id: uuid.UUID, window_start: datetime) -> int:
        return int(await self._redis.zcount(_key(tenant_id, window_start), time.time(), "+inf"))

    async def is_valid(self, tenant_id: uuid.UUID, window_start: datetime, token: str) -> bool:
        score = await self._redis.zscore(_key(tenant_id, window_start), token)
        return score is not None and float(score) > time.time()

    async def release(self, tenant_id: uuid.UUID, window_start: datetime, token: str) -> None:
        await self._redis.zrem(_key(tenant_id, window_start), token)


@dataclass
class MemoryHoldStore:
    holds: dict[str, dict[str, float]] = field(default_factory=dict)
    clock: float | None = None  # tests can freeze time

    def _now(self) -> float:
        return self.clock if self.clock is not None else time.time()

    def _live(self, key: str) -> dict[str, float]:
        now = self._now()
        live = {t: exp for t, exp in self.holds.get(key, {}).items() if exp > now}
        self.holds[key] = live
        return live

    async def try_hold(
        self, tenant_id: uuid.UUID, window_start: datetime, free_units: int, ttl_s: int
    ) -> str | None:
        live = self._live(_key(tenant_id, window_start))
        if len(live) >= free_units:
            return None
        token = secrets.token_urlsafe(16)
        live[token] = self._now() + ttl_s
        return token

    async def active_count(self, tenant_id: uuid.UUID, window_start: datetime) -> int:
        return len(self._live(_key(tenant_id, window_start)))

    async def is_valid(self, tenant_id: uuid.UUID, window_start: datetime, token: str) -> bool:
        return token in self._live(_key(tenant_id, window_start))

    async def release(self, tenant_id: uuid.UUID, window_start: datetime, token: str) -> None:
        self._live(_key(tenant_id, window_start)).pop(token, None)
