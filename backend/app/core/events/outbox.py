"""Transactional outbox: write the event in the same transaction as the change (spec 2.1, 11)."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events.types import EventType
from app.core.models import OutboxEvent


async def emit(
    db: AsyncSession, tenant_id: uuid.UUID, event_type: EventType, payload: dict[str, Any]
) -> OutboxEvent:
    event = OutboxEvent(tenant_id=tenant_id, type=event_type.value, payload=payload)
    db.add(event)
    await db.flush()
    return event
