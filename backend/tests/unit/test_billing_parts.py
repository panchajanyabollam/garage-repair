"""Phase 7 pure parts: Stripe signature checks, form encoding, Clerk key -> issuer, forwarding codes."""

from __future__ import annotations

import base64
import json

import pytest

from app.core.auth.clerk import ClerkVerifier, frontend_api_url
from app.core.services import onboarding
from app.integrations.billing.stripe_api import SignatureError, form_encode, sign, verify_webhook
from app.settings import Settings

SECRET = "whsec_unit"
BODY = json.dumps({"id": "evt_1", "type": "invoice.paid", "data": {"object": {}}}).encode()


def test_valid_signature_returns_event():
    assert verify_webhook(BODY, sign(BODY, SECRET, 1000), SECRET, now=1010)["id"] == "evt_1"


def test_extra_entries_and_rotated_secrets_are_accepted():
    good = sign(BODY, SECRET, 1000).split(",")[1]
    header = f"t=1000,v1=deadbeef,{good},v0=abc,x=1"
    assert verify_webhook(BODY, header, SECRET, now=1000)["type"] == "invoice.paid"


@pytest.mark.parametrize(
    "header,now,why",
    [
        (None, 1000, "missing"),
        ("v1=abc", 1000, "no timestamp"),
        ("t=1000", 1000, "no timestamp or v1"),
        ("t=abc,v1=x", 1000, "bad timestamp"),
        (sign(BODY, "whsec_other", 1000), 1000, "mismatch"),
        (sign(BODY, SECRET, 1000), 1000 + 301, "tolerance"),
    ],
)
def test_bad_signatures_are_refused(header, now, why):
    with pytest.raises(SignatureError, match=why.split()[0]):
        verify_webhook(BODY, header, SECRET, now=now)


def test_body_must_be_exactly_what_was_signed():
    header = sign(BODY, SECRET, 1000)
    with pytest.raises(SignatureError):
        verify_webhook(BODY + b" ", header, SECRET, now=1000)


def test_form_encode_uses_stripe_bracket_notation():
    out = form_encode(
        {
            "mode": "subscription",
            "line_items": [{"price": "p1", "quantity": 1}, {"price": "p2"}],
            "subscription_data": {"trial_period_days": 14, "metadata": {"a": "b"}},
            "skip": None,
            "flag": True,
        }
    )
    assert out == [
        ("mode", "subscription"),
        ("line_items[0][price]", "p1"),
        ("line_items[0][quantity]", "1"),
        ("line_items[1][price]", "p2"),
        ("subscription_data[trial_period_days]", "14"),
        ("subscription_data[metadata][a]", "b"),
        ("flag", "true"),
    ]


def test_clerk_issuer_and_jwks_come_from_the_publishable_key():
    pk = "pk_test_" + base64.b64encode(b"brave-fox-7.clerk.accounts.dev$").decode().rstrip("=")
    assert frontend_api_url(pk) == "https://brave-fox-7.clerk.accounts.dev"
    assert frontend_api_url("sk_test_nope") is None and frontend_api_url(None) is None
    assert frontend_api_url("pk_live_!!!") is None
    v = ClerkVerifier.from_settings(Settings(_env_file=None, CLERK_PUBLISHABLE_KEY=pk))  # type: ignore[call-arg]
    assert v is not None and v._issuer == "https://brave-fox-7.clerk.accounts.dev"
    assert ClerkVerifier.from_settings(Settings(_env_file=None)) is None  # type: ignore[call-arg]


def test_forwarding_codes_fill_in_the_ten_digit_number():
    att = onboarding.forwarding_instructions("att", "+13125550100")
    assert (att["all"], att["no_answer"], att["busy"]) == (
        "*21*3125550100#",
        "*61*3125550100#",
        "*67*3125550100#",
    )
    tm = onboarding.forwarding_instructions("tmobile", "+13125550100")
    assert tm["all"] == "**21*3125550100#" and tm["cancel_all"] == "##21#"
    rc = onboarding.forwarding_instructions("ringcentral", "+13125550100")
    assert rc["kind"] == "settings" and "3125550100" in rc["steps"]
    assert "verizon" in onboarding.forwarding_carriers()


def test_area_code_and_slug():
    assert onboarding.area_code("(312) 555-0199") == 312
    assert onboarding.area_code(None) is None and onboarding.area_code("+44 20 7946 0000") is None
    assert onboarding.slugify("Bob's Doors & More!").startswith("bob-s-doors-more-")
