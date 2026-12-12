"""Contacts: lookup by phone, find-or-create from agent/channel input."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import any_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.models import Contact
from app.core.services.errors import Invalid, NotFound


def normalize_phone(raw: str) -> str:
    """Best-effort E.164 for North America: '555 000 1111' -> '+15550001111'."""
    digits = re.sub(r"\D", "", raw or "")
    if raw.strip().startswith("+") and 8 <= len(digits) <= 15:
        return "+" + digits
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    raise Invalid(f"not a valid phone number: {raw!r}")


async def find_by_phone(db: AsyncSession, phone: str) -> Contact | None:
    e164 = normalize_phone(phone)
    return await db.scalar(
        select(Contact)
        .where(any_(Contact.phones) == e164, Contact.deleted_at.is_(None))
        .order_by(Contact.created_at.desc())
        .limit(1)
    )


async def get_contact(db: AsyncSession, contact_id: uuid.UUID) -> Contact:
    contact = await db.get(Contact, contact_id)
    if contact is None or contact.deleted_at is not None:
        raise NotFound("contact not found")
    return contact


async def upsert_contact(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    phone: str,
    name: str | None = None,
    email: str | None = None,
    address: dict[str, Any] | None = None,
    language: str | None = None,
    source: str | None = None,
) -> Contact:
    e164 = normalize_phone(phone)
    contact = await find_by_phone(db, e164)
    if contact is None:
        contact = Contact(tenant_id=tenant_id, phones=[e164], emails=[], addresses=[], tags=[], source=source)
        db.add(contact)
    if name and not contact.name:
        contact.name = name
    if email and email not in contact.emails:
        contact.emails = [*contact.emails, email]
    if address and address not in contact.addresses:
        contact.addresses = [*contact.addresses, address]
    if language:
        contact.language = language
    await db.flush()
    return contact
