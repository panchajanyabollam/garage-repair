"""FakeStripe: an in-memory Stripe for onboarding/billing tests and local dev (no account, no network).

Records customers, Checkout sessions, portal sessions and meter events. Meter events with the same
`identifier` are deduplicated, like Stripe. `event(...)` builds a webhook event and `signed(...)` its
`Stripe-Signature`, so tests drive `/v1/webhooks/stripe` exactly as Stripe would.
"""

from __future__ import annotations

import itertools
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.integrations.billing.stripe_api import StripeError, sign


@dataclass
class FakeStripeAPI:
    customers: dict[str, dict[str, Any]] = field(default_factory=dict)
    checkout_sessions: dict[str, dict[str, Any]] = field(default_factory=dict)
    portal_sessions: list[dict[str, Any]] = field(default_factory=list)
    meter_events: dict[str, dict[str, Any]] = field(default_factory=dict)  # by identifier
    fail_next: list[str] = field(default_factory=list)  # method names that raise once
    _by_idem: dict[str, str] = field(default_factory=dict)
    _ids: itertools.count[int] = field(default_factory=lambda: itertools.count(1))

    def _id(self, prefix: str) -> str:
        return f"{prefix}_{next(self._ids):04d}{uuid.uuid4().hex[:10]}"

    def _maybe_fail(self, method: str) -> None:
        if method in self.fail_next:
            self.fail_next.remove(method)
            raise StripeError(500, f"fake failure in {method}")

    async def create_customer(
        self, *, name: str, email: str | None, metadata: dict[str, str], idempotency_key: str
    ) -> dict[str, Any]:
        self._maybe_fail("create_customer")
        if idempotency_key in self._by_idem:
            return self.customers[self._by_idem[idempotency_key]]
        cid = self._id("cus")
        self.customers[cid] = {"id": cid, "name": name, "email": email, "metadata": metadata}
        self._by_idem[idempotency_key] = cid
        return self.customers[cid]

    async def create_checkout_session(self, params: dict[str, Any]) -> dict[str, Any]:
        self._maybe_fail("create_checkout_session")
        sid = self._id("cs_test")
        session = {**params, "id": sid, "object": "checkout.session", "url": f"https://checkout.fake/{sid}"}
        self.checkout_sessions[sid] = session
        return session

    async def create_portal_session(self, *, customer: str, return_url: str) -> dict[str, Any]:
        self._maybe_fail("create_portal_session")
        sid = self._id("bps")
        out = {"id": sid, "customer": customer, "return_url": return_url, "url": f"https://portal.fake/{sid}"}
        self.portal_sessions.append(out)
        return out

    async def create_meter_event(
        self, *, event_name: str, customer: str, value: int, identifier: str, timestamp: int
    ) -> dict[str, Any]:
        self._maybe_fail("create_meter_event")
        event = {
            "event_name": event_name,
            "identifier": identifier,
            "timestamp": timestamp,
            "payload": {"value": str(value), "stripe_customer_id": customer},
        }
        self.meter_events.setdefault(identifier, event)
        return self.meter_events[identifier]

    async def aclose(self) -> None:
        return None

    # --- webhook helpers (tests) ---
    def event(self, type_: str, obj: dict[str, Any], event_id: str | None = None) -> bytes:
        return json.dumps(
            {
                "id": event_id or self._id("evt"),
                "object": "event",
                "type": type_,
                "created": int(time.time()),
                "data": {"object": obj},
            }
        ).encode()

    @staticmethod
    def signed(payload: bytes, secret: str, timestamp: int | None = None) -> str:
        return sign(payload, secret, timestamp)
