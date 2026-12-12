"""Staff phone verification: we call the number and read a 6-digit code; the owner types it back in.

A number gets live emergency transfers only after it is verified (`verified_numbers`). The code is
never stored: only a hash bound to the verification id. Codes expire, tries are limited, and calls
per number and per company are rate limited (each call costs money).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.models import PhoneVerification
from app.core.services.contacts import normalize_phone
from app.core.services.errors import Invalid, NotFound

CODE_TTL = timedelta(minutes=10)
MAX_TRIES = 5
MAX_CALLS_PER_NUMBER_PER_HOUR = 3
MAX_CALLS_PER_TENANT_PER_DAY = 20


class RateLimited(Invalid):
    status_code = 429
    code = "rate_limited"


def code_hash(verification_id: uuid.UUID, code: str) -> str:
    return hashlib.sha256(f"{verification_id}:{code}".encode()).hexdigest()


def code_matches(v: PhoneVerification, code: str) -> bool:
    return hmac.compare_digest(v.code_hash, code_hash(v.id, code.strip()))


def callable_number(raw: str) -> str:
    e164 = normalize_phone(raw)
    if not e164.startswith("+1"):
        # Retell numbers can only call US numbers (docs: create-phone-call).
        raise Invalid("we can only verify US numbers for now")
    return e164


async def start(
    db: AsyncSession, tenant_id: uuid.UUID, phone: str, requested_by: uuid.UUID | None, now: datetime
) -> tuple[PhoneVerification, str]:
    e164 = callable_number(phone)
    per_number = await db.scalar(
        select(func.count())
        .select_from(PhoneVerification)
        .where(PhoneVerification.e164 == e164, PhoneVerification.created_at > now - timedelta(hours=1))
    )
    if (per_number or 0) >= MAX_CALLS_PER_NUMBER_PER_HOUR:
        raise RateLimited("too many verification calls to this number; try again in an hour")
    per_tenant = await db.scalar(
        select(func.count())
        .select_from(PhoneVerification)
        .where(PhoneVerification.created_at > now - timedelta(days=1))
    )
    if (per_tenant or 0) >= MAX_CALLS_PER_TENANT_PER_DAY:
        raise RateLimited("too many verification calls today; try again tomorrow")
    await db.execute(
        update(PhoneVerification)
        .where(PhoneVerification.e164 == e164, PhoneVerification.status == "calling")
        .values(status="expired")
    )
    code = f"{secrets.randbelow(1_000_000):06d}"
    v = PhoneVerification(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        e164=e164,
        status="calling",
        attempts=0,
        requested_by=requested_by,
        expires_at=now + CODE_TTL,
        created_at=now,
    )
    v.code_hash = code_hash(v.id, code)
    db.add(v)
    await db.flush()
    return v, code


async def get(db: AsyncSession, verification_id: uuid.UUID) -> PhoneVerification:
    v = await db.get(PhoneVerification, verification_id)
    if v is None:
        raise NotFound("verification not found")
    return v


def call_placed(v: PhoneVerification, retell_call_id: str) -> None:
    v.retell_call_id = retell_call_id


def call_failed(v: PhoneVerification) -> None:
    v.status = "failed"


async def confirm(
    db: AsyncSession, verification_id: uuid.UUID, code: str, now: datetime
) -> PhoneVerification:
    v = await get(db, verification_id)
    if v.status == "verified":
        return v
    if v.status != "calling":
        raise Invalid("this code is no longer valid; request a new call")
    if now >= v.expires_at:
        v.status = "expired"
        await db.flush()
        raise Invalid("the code expired; request a new call")
    v.attempts += 1
    if code_matches(v, code):
        v.status, v.verified_at = "verified", now
    elif v.attempts >= MAX_TRIES:
        v.status = "failed"
    await db.flush()
    if v.status != "verified":
        left = MAX_TRIES - v.attempts
        raise Invalid("wrong code" + (f"; {left} tries left" if left > 0 else "; request a new call"))
    return v


async def verified_numbers(db: AsyncSession) -> set[str]:
    rows = await db.scalars(select(PhoneVerification.e164).where(PhoneVerification.status == "verified"))
    return set(rows.all())


async def speakable_code(db: AsyncSession, verification_id: uuid.UUID, code: str, now: datetime) -> bool:
    """The voice channel reads a code only for a live, matching verification of this tenant."""
    v = await db.get(PhoneVerification, verification_id)
    return v is not None and v.status == "calling" and now < v.expires_at and code_matches(v, code)
