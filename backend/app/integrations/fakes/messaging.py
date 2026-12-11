"""In-memory email, SMS and blob fakes: everything sent is captured for assertions."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from app.integrations.messaging.base import Email, NotConfigured, Sms


@dataclass
class FakeEmail:
    name: str = "fake"
    sent: list[Email] = field(default_factory=list)
    _ids: itertools.count[int] = field(default_factory=lambda: itertools.count(1))

    async def send(self, msg: Email) -> str:
        self.sent.append(msg)
        return f"fake-email-{next(self._ids)}"


@dataclass
class FakeSms:
    name: str = "fake"
    sent: list[Sms] = field(default_factory=list)
    require_from: bool = False  # customer SMS: needs the tenant's number
    _ids: itertools.count[int] = field(default_factory=lambda: itertools.count(1))

    async def send(self, msg: Sms) -> str:
        if self.require_from and not msg.from_number:
            raise NotConfigured("no SMS number")
        self.sent.append(msg)
        return f"fake-sms-{next(self._ids)}"


@dataclass
class FakeBlobStore:
    blobs: dict[str, tuple[bytes, str]] = field(default_factory=dict)

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        self.blobs[key] = (data, content_type)
