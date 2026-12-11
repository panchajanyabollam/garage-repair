"""Worker entrypoint: `python -m app.main_worker <queue>`, or `all` (outbox relay + every queue in one
process: the low-cost staging layout; production can run one service per queue)."""

from __future__ import annotations

import asyncio
import signal
import socket
import sys

from app.observability.logging import configure_logging
from app.observability.sentry import init_sentry
from app.settings import QueueBackend, get_settings

# Importing registers each module's @handler queues.
from app.workers import onboarding as _onboarding  # noqa: F401
from app.workers import postcall as _postcall  # noqa: F401
from app.workers import voice as _voice  # noqa: F401
from app.workers.queue import MemoryQueue, Queue, RedisStreamsQueue
from app.workers.runtime import HANDLERS, run_worker


def build_queue(consumer: str) -> Queue:
    settings = get_settings()
    if settings.QUEUE_BACKEND is QueueBackend.redis:
        return RedisStreamsQueue(settings.REDIS_URL, consumer=consumer)
    if settings.QUEUE_BACKEND is QueueBackend.memory:
        return MemoryQueue()
    raise SystemExit("QUEUE_BACKEND=sqs arrives with the AWS deployment phase (8)")


async def _main(name: str) -> None:
    settings = get_settings()
    configure_logging(settings.LOG_LEVEL, json=settings.LOG_JSON)
    init_sentry(settings, component=f"worker-{name}")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    queue = build_queue(consumer=f"{name}-{socket.gethostname()}")
    try:
        if name == "outbox_relay":
            await _run_relay(queue, stop, settings.WORKER_HEARTBEAT_FILE)
        elif name == "all":
            hb, block = settings.WORKER_HEARTBEAT_FILE, settings.WORKER_POLL_BLOCK_MS
            jobs = [_run_relay(queue, stop, hb)]
            jobs += [run_worker(queue, q, hb, block, stop) for q in sorted(HANDLERS) if q != "system"]
            await asyncio.gather(*jobs)
        else:
            await run_worker(queue, name, settings.WORKER_HEARTBEAT_FILE, settings.WORKER_POLL_BLOCK_MS, stop)
    finally:
        await queue.close()


async def _run_relay(queue: Queue, stop: asyncio.Event, heartbeat_file: str) -> None:
    """`python -m app.main_worker outbox_relay`: outbox -> queues (runs as admin_user)."""
    from app.core.db.session import admin_engine
    from app.core.events.relay import run_relay
    from app.workers.runtime import write_heartbeat

    async def beat() -> None:
        while not stop.is_set():
            write_heartbeat(heartbeat_file)
            await asyncio.sleep(5)

    beater = asyncio.create_task(beat())
    try:
        await run_relay(admin_engine(), queue, stop)
    finally:
        beater.cancel()


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -m app.main_worker <queue>|all")
    asyncio.run(_main(sys.argv[1]))


if __name__ == "__main__":
    main()
