"""Readiness against real Postgres and Redis. Runs in CI (service containers) and `make test-integration`."""

from __future__ import annotations

import os

import pytest

from app.observability.health import default_checks, run_checks
from app.settings import Settings
from app.workers.queue import Message, RedisStreamsQueue

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("DOORDESK_INTEGRATION"), reason="set DOORDESK_INTEGRATION=1"),
]


async def test_postgres_and_redis_are_ready():
    results = await run_checks(default_checks(Settings(_env_file=None)))  # type: ignore[call-arg]
    assert all(r.ok for r in results), results


async def test_app_role_is_not_superuser_and_cannot_bypass_rls():
    import asyncpg

    dsn = Settings(_env_file=None).DATABASE_URL.replace("+asyncpg", "")  # type: ignore[call-arg]
    conn = await asyncpg.connect(dsn)
    try:
        row = await conn.fetchrow("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
    finally:
        await conn.close()
    assert row["rolsuper"] is False and row["rolbypassrls"] is False


async def test_redis_streams_queue_roundtrip():
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    q = RedisStreamsQueue(s.REDIS_URL, consumer="test")
    name = f"itest-{os.getpid()}"
    try:
        await q.send(name, {"type": "ping"})
        msgs: list[Message] = await q.receive(name, block_ms=1000)
        assert [m.body for m in msgs] == [{"type": "ping"}]
        await q.ack(msgs[0])
    finally:
        await q._redis.delete(f"q:{name}")
        await q.close()
