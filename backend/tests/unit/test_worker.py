from __future__ import annotations

import asyncio

import pytest

from app.workers import runtime
from app.workers.healthcheck import is_healthy
from app.workers.queue import MemoryQueue, Message


async def test_successful_handler_acks(tmp_path):
    q = MemoryQueue()
    await q.send("system", {"type": "ping"})
    n = await runtime.process_batch(q, "system", runtime.system_handler, block_ms=100)
    assert n == 1
    assert q.acked == ["1"]


async def test_failing_handler_does_not_ack():
    q = MemoryQueue()
    await q.send("boom", {})

    async def fail(_: Message) -> None:
        raise RuntimeError("nope")

    await runtime.process_batch(q, "boom", fail, block_ms=100)
    assert q.acked == []


async def test_run_worker_writes_heartbeat_and_stops(tmp_path):
    hb = tmp_path / "hb"
    stop = asyncio.Event()
    q = MemoryQueue()
    task = asyncio.create_task(runtime.run_worker(q, "system", str(hb), block_ms=20, stop=stop))
    await asyncio.sleep(0.1)
    stop.set()
    await asyncio.wait_for(task, 1)
    assert is_healthy(str(hb), max_age_s=5)


async def test_unknown_queue_refuses_to_start(tmp_path):
    with pytest.raises(SystemExit):
        await runtime.run_worker(MemoryQueue(), "no-such-queue", str(tmp_path / "hb"))


def test_stale_or_missing_heartbeat_is_unhealthy(tmp_path):
    assert not is_healthy(str(tmp_path / "missing"), 30)
    (tmp_path / "old").write_text("0")
    assert not is_healthy(str(tmp_path / "old"), 30)


async def test_worker_survives_broker_errors(tmp_path):
    class FlakyQueue(MemoryQueue):
        calls = 0

        async def receive(self, queue, block_ms):
            FlakyQueue.calls += 1
            if FlakyQueue.calls == 1:
                raise ConnectionError("redis down")
            return await super().receive(queue, block_ms)

    stop = asyncio.Event()
    q = FlakyQueue()
    await q.send("system", {"type": "ping"})
    task = asyncio.create_task(runtime.run_worker(q, "system", str(tmp_path / "hb"), block_ms=20, stop=stop))
    for _ in range(100):
        if q.acked:
            break
        await asyncio.sleep(0.02)
    stop.set()
    await asyncio.wait_for(task, 2)
    assert q.acked == ["1"]
