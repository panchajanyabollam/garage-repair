"""`Idempotency-Key` for mutating endpoints (spec 6).

Within the request's transaction we INSERT the key first. A concurrent request with the same key blocks on
the unique index until the first commits, then sees the stored response and replays it. Same key with a
different body is a 422. Keys are per tenant.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.models import IdempotencyKey
from app.core.services.errors import Conflict, Invalid


def request_hash(method: str, path: str, body: Any) -> str:
    raw = json.dumps({"m": method, "p": path, "b": body}, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


async def run_idempotent(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    key: str | None,
    fingerprint: str,
    fn: Callable[[], Awaitable[tuple[int, Any]]],
) -> tuple[int, Any, bool]:
    """Returns (status_code, json_body, replayed)."""
    if not key:
        status, body = await fn()
        return status, body, False
    if len(key) > 200:
        raise Invalid("Idempotency-Key too long (max 200)")
    inserted = await db.scalar(
        insert(IdempotencyKey)
        .values(id=uuid.uuid4(), tenant_id=tenant_id, key=key, request_hash=fingerprint)
        .on_conflict_do_nothing(index_elements=["tenant_id", "key"])
        .returning(IdempotencyKey.id)
    )
    if inserted is None:
        existing = await db.scalar(select(IdempotencyKey).where(IdempotencyKey.key == key))
        if existing is None or existing.status_code is None:
            raise Conflict("a request with this Idempotency-Key is still in progress")
        if existing.request_hash != fingerprint:
            raise Invalid("Idempotency-Key was already used with a different request")
        return existing.status_code, existing.response, True
    status, body = await fn()
    row = await db.get(IdempotencyKey, inserted)
    assert row is not None
    row.status_code, row.response = status, body
    await db.flush()
    return status, body, False
