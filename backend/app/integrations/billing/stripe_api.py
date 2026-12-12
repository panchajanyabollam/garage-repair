"""Stripe (BUILD_SPEC 12.4): customers, Checkout, Customer Portal, Billing Meter events, webhook signatures.

Plain HTTPS (form-encoded, as Stripe's API expects), no SDK. Docs checked 2026-12-11:
- Meter events: POST /v1/billing/meter_events with `event_name`, `payload[value]`,
  `payload[stripe_customer_id]`, optional `identifier` (dedupes repeats) and `timestamp` (within 35 days).
- Webhooks: header `Stripe-Signature: t=<unix>,v1=<hex>[,v1=...][,v0=...]`; HMAC-SHA256 with the endpoint's
  whsec secret over "<t>.<raw body>"; reject if no v1 matches or the timestamp is outside the tolerance.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import TYPE_CHECKING, Any, Protocol

import httpx

if TYPE_CHECKING:
    from app.settings import Settings

API = "https://api.stripe.com"
DEFAULT_TOLERANCE_S = 300


class StripeError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"stripe {status}: {message}")
        self.status = status


class SignatureError(Exception):
    pass


class BillingAPI(Protocol):
    async def create_customer(
        self, *, name: str, email: str | None, metadata: dict[str, str], idempotency_key: str
    ) -> dict[str, Any]: ...

    async def create_checkout_session(self, params: dict[str, Any]) -> dict[str, Any]: ...

    async def create_portal_session(self, *, customer: str, return_url: str) -> dict[str, Any]: ...

    async def create_meter_event(
        self, *, event_name: str, customer: str, value: int, identifier: str, timestamp: int
    ) -> dict[str, Any]: ...

    async def aclose(self) -> None: ...


def form_encode(data: dict[str, Any], prefix: str = "") -> list[tuple[str, str]]:
    """Stripe's bracket notation: {"a": {"b": 1}, "l": [{"x": 2}]} -> a[b]=1, l[0][x]=2."""
    out: list[tuple[str, str]] = []
    for key, value in data.items():
        name = f"{prefix}[{key}]" if prefix else str(key)
        if value is None:
            continue
        if isinstance(value, dict):
            out.extend(form_encode(value, name))
        elif isinstance(value, list):
            for i, item in enumerate(value):
                if isinstance(item, dict):
                    out.extend(form_encode(item, f"{name}[{i}]"))
                else:
                    out.append((f"{name}[{i}]", _scalar(item)))
        else:
            out.append((name, _scalar(value)))
    return out


def _scalar(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


class HttpStripeAPI:
    def __init__(self, secret_key: str, base_url: str = API, timeout_s: float = 20.0) -> None:
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout_s, auth=(secret_key, ""))

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _post(self, path: str, data: dict[str, Any], idempotency_key: str | None = None) -> Any:
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        resp = await self._client.post(path, data=dict(form_encode(data)), headers=headers)
        if resp.status_code >= 400:
            try:
                msg = resp.json().get("error", {}).get("message", resp.text)
            except ValueError:
                msg = resp.text
            raise StripeError(resp.status_code, str(msg)[:300])
        return resp.json()

    async def create_customer(
        self, *, name: str, email: str | None, metadata: dict[str, str], idempotency_key: str
    ) -> dict[str, Any]:
        return dict(
            await self._post(
                "/v1/customers",
                {"name": name, "email": email, "metadata": metadata},
                idempotency_key,
            )
        )

    async def create_checkout_session(self, params: dict[str, Any]) -> dict[str, Any]:
        return dict(await self._post("/v1/checkout/sessions", params))

    async def create_portal_session(self, *, customer: str, return_url: str) -> dict[str, Any]:
        return dict(
            await self._post("/v1/billing_portal/sessions", {"customer": customer, "return_url": return_url})
        )

    async def create_meter_event(
        self, *, event_name: str, customer: str, value: int, identifier: str, timestamp: int
    ) -> dict[str, Any]:
        return dict(
            await self._post(
                "/v1/billing/meter_events",
                {
                    "event_name": event_name,
                    "identifier": identifier,
                    "timestamp": timestamp,
                    "payload": {"value": value, "stripe_customer_id": customer},
                },
            )
        )


def sign(payload: bytes, secret: str, timestamp: int | None = None) -> str:
    """A `Stripe-Signature` header value for `payload` (tests and the fake use this)."""
    ts = int(time.time()) if timestamp is None else timestamp
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={ts},v1={mac}"


def verify_webhook(
    payload: bytes,
    header: str | None,
    secret: str,
    *,
    tolerance_s: int = DEFAULT_TOLERANCE_S,
    now: float | None = None,
) -> dict[str, Any]:
    """Check the signature over the raw body and return the parsed event. Raises SignatureError."""
    if not header:
        raise SignatureError("missing Stripe-Signature header")
    ts: int | None = None
    sigs: list[str] = []
    for part in header.split(","):
        key, _, value = part.strip().partition("=")
        if key == "t":
            try:
                ts = int(value)
            except ValueError as exc:
                raise SignatureError("bad timestamp") from exc
        elif key == "v1":
            sigs.append(value)
    if ts is None or not sigs:
        raise SignatureError("no timestamp or v1 signature")
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, s) for s in sigs):
        raise SignatureError("signature mismatch")
    current = time.time() if now is None else now
    if tolerance_s > 0 and abs(current - ts) > tolerance_s:
        raise SignatureError("timestamp outside tolerance")
    try:
        event: dict[str, Any] = json.loads(payload)
    except ValueError as exc:
        raise SignatureError("body is not JSON") from exc
    return event


def build_billing_api(settings: Settings) -> BillingAPI:
    backend = settings.BILLING_BACKEND or ("fake" if settings.USE_FAKES else "stripe")
    if backend == "fake":
        from app.integrations.fakes.billing import FakeStripeAPI

        return FakeStripeAPI()
    if settings.STRIPE_SECRET_KEY is None:
        raise RuntimeError("STRIPE_SECRET_KEY is required when BILLING_BACKEND=stripe")
    return HttpStripeAPI(settings.STRIPE_SECRET_KEY.get_secret_value())
