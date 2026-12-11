"""Health checks. Liveness never touches dependencies; readiness checks each one.

Checks are plain async callables registered by name so tests can swap them for fakes.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.settings import Settings

HealthCheck = Callable[[], Awaitable[None]]


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    latency_ms: float
    error: str | None = None


async def run_checks(checks: dict[str, HealthCheck], timeout_s: float = 2.0) -> list[CheckResult]:
    async def _one(name: str, check: HealthCheck) -> CheckResult:
        start = time.perf_counter()
        try:
            await asyncio.wait_for(check(), timeout=timeout_s)
            return CheckResult(name, True, round((time.perf_counter() - start) * 1000, 1))
        except Exception as exc:
            return CheckResult(
                name, False, round((time.perf_counter() - start) * 1000, 1), f"{type(exc).__name__}: {exc}"
            )

    return list(await asyncio.gather(*(_one(n, c) for n, c in checks.items())))


def postgres_check(settings: Settings) -> HealthCheck:
    async def check() -> None:
        import asyncpg

        dsn = settings.DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")
        conn = await asyncpg.connect(dsn, timeout=2)
        try:
            await conn.fetchval("SELECT 1")
        finally:
            await conn.close()

    return check


def redis_check(settings: Settings) -> HealthCheck:
    async def check() -> None:
        from redis.asyncio import Redis

        client = Redis.from_url(settings.REDIS_URL, socket_connect_timeout=2)
        try:
            await client.ping()
        finally:
            await client.aclose()

    return check


def default_checks(settings: Settings) -> dict[str, HealthCheck]:
    """Postgres and Redis are hard dependencies of the API (Redis: cache, locks, rate limits)."""
    return {"postgres": postgres_check(settings), "redis": redis_check(settings)}
