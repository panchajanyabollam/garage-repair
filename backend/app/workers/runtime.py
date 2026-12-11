"""Worker runtime: one process per queue, handler registry, heartbeat for container health checks."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

from app.observability.logging import bind_context, clear_context, get_logger
from app.workers.queue import Message, Queue

log = get_logger(__name__)

Handler = Callable[[Message], Awaitable[None]]

# queue name -> handler. Later phases register summarizer, notifier, lead_responder, ... here.
HANDLERS: dict[str, Handler] = {}


def handler(queue: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        HANDLERS[queue] = fn
        return fn

    return register


@handler("system")
async def system_handler(message: Message) -> None:
    """Phase 0 smoke queue: `{"type": "ping"}` is logged and acked."""
    if message.body.get("type") == "ping":
        log.info("worker.ping", message_id=message.id)


def write_heartbeat(path: str) -> None:
    Path(path).write_text(str(time.time()))


async def process_batch(queue: Queue, name: str, fn: Handler, block_ms: int) -> int:
    messages = await queue.receive(name, block_ms)
    for message in messages:
        clear_context()
        bind_context(queue=name, message_id=message.id)
        try:
            await fn(message)
        except Exception:
            # Not acked -> redelivered. Backoff, max attempts and DLQ arrive with Phase 2 outbox work.
            log.exception("worker.handler_failed")
            continue
        await queue.ack(message)
    return len(messages)


async def run_worker(
    queue: Queue,
    name: str,
    heartbeat_file: str,
    block_ms: int = 5000,
    stop: asyncio.Event | None = None,
) -> None:
    if name not in HANDLERS:
        raise SystemExit(f"unknown queue {name!r}; known: {sorted(HANDLERS)}")
    fn = HANDLERS[name]
    stop = stop or asyncio.Event()
    log.info("worker.start", queue=name)
    backoff = 0.5
    while not stop.is_set():
        write_heartbeat(heartbeat_file)
        try:
            await process_batch(queue, name, fn, block_ms)
            backoff = 0.5
        except Exception:
            # Broker unavailable (e.g. Redis restart): keep the process alive, back off, retry.
            log.exception("worker.receive_failed", retry_in_s=backoff)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=backoff)
            backoff = min(backoff * 2, 30.0)
    log.info("worker.stop", queue=name)
