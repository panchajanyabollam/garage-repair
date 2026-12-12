"""Messaging adapters (BUILD_SPEC 10.1, 10.2): email, staff SMS, customer SMS. One protocol per kind.

Staff SMS provider is an open decision (`STAFF_SMS_PROVIDER=aws|retell|none`); customer SMS is Retell only.
Every implementation has an in-memory fake in `integrations/fakes/messaging.py`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class MessagingError(Exception):
    pass


class NotConfigured(MessagingError):
    """The channel can't send yet (no provider, no A2P approval, no sender): skip, don't retry."""


@dataclass(frozen=True)
class Email:
    to: str
    subject: str
    text: str
    html: str | None = None
    reply_to: str | None = None
    tag: str | None = None
    metadata: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Sms:
    to: str
    body: str
    from_number: str | None = None  # customer SMS: the tenant's Retell number
    metadata: dict[str, str] = field(default_factory=dict)


class EmailSender(Protocol):
    name: str

    async def send(self, msg: Email) -> str: ...


class SmsSender(Protocol):
    name: str

    async def send(self, msg: Sms) -> str: ...


def segments(body: str) -> int:
    """SMS segments for costing: GSM-7 160/153, otherwise UCS-2 70/67."""
    gsm = all(ord(c) < 128 for c in body)
    single, multi = (160, 153) if gsm else (70, 67)
    n = len(body)
    return 1 if n <= single else -(-n // multi)
