"""Worker entrypoint: `python -m app.main_worker <queue>`."""

from __future__ import annotations

import asyncio
import signal
import socket
import sys

from app.observability.logging import configure_logging
from app.observability.sentry import init_sentry
from app.settings import QueueBackend, get_settings
from app.workers.queue import MemoryQueue, Queue, RedisStreamsQueue
from app.workers.runtime import run_worker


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
        await run_worker(queue, name, settings.WORKER_HEARTBEAT_FILE, settings.WORKER_POLL_BLOCK_MS, stop)
    finally:
        await queue.close()


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: python -m app.main_worker <queue>")
    asyncio.run(_main(sys.argv[1]))


if __name__ == "__main__":
    main()
