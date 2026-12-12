"""At-least-once delivery, exactly-once effects: skip a message a consumer already finished.

The key is the outbox `event_id` (stable across relay retries), falling back to the transport id.
The row is written only after the handler succeeds, so a crash mid-handler means a redelivery runs it
again; handlers therefore also dedupe their own side effects (notification claims, cost rows).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db.session import platform_session
from app.core.models import ProcessedMessage
from app.observability.logging import get_logger
from app.workers.queue import Message

log = get_logger(__name__)


def message_key(message: Message) -> str:
    return str(message.body.get("event_id") or message.id)


async def already_processed(consumer: str, key: str, engine: AsyncEngine | None = None) -> bool:
    async with platform_session(engine) as db:
        row = await db.scalar(
            select(ProcessedMessage.message_id).where(
                ProcessedMessage.consumer == consumer, ProcessedMessage.message_id == key
            )
        )
    return row is not None


async def mark_processed(consumer: str, key: str, engine: AsyncEngine | None = None) -> None:
    async with platform_session(engine) as db:
        await db.execute(
            insert(ProcessedMessage).values(consumer=consumer, message_id=key).on_conflict_do_nothing()
        )


async def once(
    consumer: str, message: Message, fn: Callable[[], Awaitable[object]], engine: AsyncEngine | None = None
) -> bool:
    """Run `fn` unless `consumer` already finished this message. Returns True if it ran."""
    key = message_key(message)
    if await already_processed(consumer, key, engine):
        log.info("worker.duplicate_skipped", consumer=consumer, key=key)
        return False
    await fn()
    await mark_processed(consumer, key, engine)
    return True
