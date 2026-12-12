"""Outbox relay: moves unpublished outbox rows to worker queues.

Runs as `admin_user` (BYPASSRLS) because it serves every tenant; it only reads/updates `outbox_events`.
Rows are claimed with FOR UPDATE SKIP LOCKED so several relays can run. Delivery is at-least-once:
the queue message carries `event_id` and consumers dedupe via `processed_messages`.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.events.types import queues_for
from app.core.models import OutboxEvent
from app.observability.logging import get_logger
from app.workers.queue import Queue

log = get_logger(__name__)
MAX_ATTEMPTS = 10


async def relay_once(admin_engine: AsyncEngine, queue: Queue, batch: int = 100) -> int:
    maker = async_sessionmaker(admin_engine, expire_on_commit=False)
    async with maker() as db, db.begin():
        rows = (
            await db.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.published_at.is_(None), OutboxEvent.attempts < MAX_ATTEMPTS)
                .order_by(OutboxEvent.id)
                .limit(batch)
                .with_for_update(skip_locked=True)
            )
        ).all()
        for event in rows:
            await _publish(db, queue, event)
        return len(rows)


async def _publish(db: AsyncSession, queue: Queue, event: OutboxEvent) -> None:
    body = {
        "event_id": str(event.id),
        "tenant_id": str(event.tenant_id),
        "type": event.type,
        "payload": event.payload,
        "created_at": event.created_at.isoformat(),
    }
    event.attempts += 1
    try:
        for name in queues_for(event.type):
            await queue.send(name, body)
    except Exception:
        log.exception("outbox.publish_failed", event_id=str(event.id), attempts=event.attempts)
        return
    event.published_at = datetime.now(UTC)


async def run_relay(
    admin_engine: AsyncEngine, queue: Queue, stop: asyncio.Event, idle_sleep_s: float = 0.5
) -> None:
    log.info("outbox.relay_start")
    while not stop.is_set():
        try:
            moved = await relay_once(admin_engine, queue)
        except Exception:
            log.exception("outbox.relay_error")
            moved = 0
        if moved == 0:
            try:
                await asyncio.wait_for(stop.wait(), timeout=idle_sleep_s)
            except TimeoutError:
                pass
