"""Inbound webhook receipts (platform-level, before the tenant is known): dedupe provider retries.

Handlers are idempotent; the receipt only skips work we already finished. It is written after the work
commits, so a failure mid-way lets the provider's retry run it again.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db.session import platform_session
from app.core.models import WebhookReceipt


async def seen(provider: str, key: str, engine: AsyncEngine | None = None) -> bool:
    async with platform_session(engine) as db:
        row = await db.scalar(
            select(WebhookReceipt.id).where(
                WebhookReceipt.idempotency_key == key, WebhookReceipt.provider == provider
            )
        )
    return row is not None


async def record(
    provider: str, key: str, status: str = "processed", engine: AsyncEngine | None = None
) -> None:
    async with platform_session(engine) as db:
        await db.execute(
            insert(WebhookReceipt)
            .values(provider=provider, idempotency_key=key, status=status)
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
        )
