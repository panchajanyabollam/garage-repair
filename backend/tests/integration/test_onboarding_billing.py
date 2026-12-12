"""Phase 7: self-serve signup, the recorded/resumable provisioner, Stripe checkout + webhooks, dunning,
metered usage, plan limits and call-forwarding codes. Real Postgres; Stripe and Retell are fakes."""

from __future__ import annotations

import dataclasses
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import SecretStr
from sqlalchemy import select

from app.channels.voice.retell.agent_provisioner import unassign_number
from app.channels.voice.retell.router import build_voice_deps
from app.core.api.v1.onboarding import fake_checkout_allowed
from app.core.auth.clerk import ClerkVerifier
from app.core.auth.resolvers import default_resolvers
from app.core.config.effective import MemoryConfigCache
from app.core.db.session import tenant_session
from app.core.models import Call, Plan, ProvisioningStep, Tenant, User
from app.core.services import billing
from app.core.services.holds import MemoryHoldStore
from app.core.services.telephony import resolve_number
from app.integrations.fakes.billing import FakeStripeAPI
from app.integrations.fakes.messaging import FakeEmail
from app.integrations.fakes.retell import FakeRetellAPI
from app.main_api import create_app
from app.settings import Env
from app.workers import billing as billing_sweeps
from app.workers.onboarding import MAX_ATTEMPTS, ProvisionDeps, StepFailed, run_provisioning

ISSUER = "https://clerk.signup.test"
ORIGIN = "http://localhost:3000"
WHSEC = "whsec_test_secret"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = (
    KEY.public_key()
    .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    .decode()
)


def clerk_token(sub: str, org: str | None) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "sub": sub,
        "iss": ISSUER,
        "iat": now,
        "nbf": now - 5,
        "exp": now + 60,
        "azp": ORIGIN,
    }
    if org:
        claims["o"] = {"id": org, "rol": "admin"}
    return jwt.encode(claims, KEY, algorithm="RS256")


@pytest.fixture
async def env(live_settings, app_engine, admin_engine):
    settings = live_settings.model_copy(
        update={
            "ENV": Env.test,
            "AUTH_DEV_LOGIN": True,
            "USE_FAKES": True,
            "BILLING_BACKEND": "fake",
            "STRIPE_WEBHOOK_SECRET": SecretStr(WHSEC),
            "CLERK_ISSUER": ISSUER,
        }
    )
    now = datetime.now(UTC).replace(microsecond=0)
    app = create_app(
        settings,
        health_checks={},
        config_cache=MemoryConfigCache(),
        hold_store=MemoryHoldStore(),
        tenant_resolvers=default_resolvers(
            settings, ClerkVerifier(issuer=ISSUER, public_key=PEM, authorized_parties=[ORIGIN])
        ),
        clock=lambda: now,
    )
    app.state.db_engine = app_engine
    stripe = FakeStripeAPI()
    app.state.billing = stripe
    voice = build_voice_deps(settings, app_engine, clock=lambda: now)
    app.state.voice = voice
    deps = ProvisionDeps(voice=voice, email=FakeEmail())
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")  # type: ignore[arg-type]
    yield {
        "http": client,
        "settings": settings,
        "stripe": stripe,
        "deps": deps,
        "retell": voice.retell,
        "now": now,
        "engine": app_engine,
        "admin": admin_engine,
    }
    await client.aclose()


async def dev_signup(env, **over: Any) -> tuple[uuid.UUID, dict[str, str]]:
    body = {
        "company_name": f"Signup Doors {uuid.uuid4().hex[:6]}",
        "owner_name": "Olivia Owner",
        "owner_email": f"olivia+{uuid.uuid4().hex[:6]}@example.com",
        "business_phone": "(312) 555-0199",
        "business_shape": "solo",
        **over,
    }
    r = await env["http"].post("/v1/dev/signup", json=body)
    assert r.status_code == 201, r.text
    out = r.json()
    return uuid.UUID(out["tenant_id"]), {"authorization": f"Bearer {out['token']}"}


def stripe_post(env, type_: str, obj: dict[str, Any], event_id: str | None = None, secret: str = WHSEC):
    payload = env["stripe"].event(type_, obj, event_id)
    sig = FakeStripeAPI.signed(payload, secret)
    return env["http"].post(
        "/v1/webhooks/stripe",
        content=payload,
        headers={"stripe-signature": sig, "content-type": "application/json"},
    )


async def tenant(env, tid: uuid.UUID) -> Tenant:
    async with tenant_session(tid, env["engine"]) as db:
        t = await db.get(Tenant, tid)
        assert t is not None
        db.expunge(t)
        return t


async def step_rows(env, tid: uuid.UUID) -> dict[str, ProvisioningStep]:
    async with tenant_session(tid, env["engine"]) as db:
        rows = (await db.scalars(select(ProvisioningStep))).all()
        for r in rows:
            db.expunge(r)
        return {r.step: r for r in rows}


async def pay(env, tid: uuid.UUID, auth: dict[str, str], plan: str = "tier2") -> None:
    r = await env["http"].post("/v1/billing/checkout", json={"plan_code": plan}, headers=auth)
    assert r.status_code == 200, r.text
    customer = (await tenant(env, tid)).stripe_customer_id
    meta = {"tenant_id": str(tid), "plan_code": plan}
    assert (
        await stripe_post(
            env,
            "checkout.session.completed",
            {"customer": customer, "subscription": "sub_1", "metadata": meta},
        )
    ).status_code == 200
    trial_end = int((env["now"] + timedelta(days=14)).timestamp())
    sub = {
        "id": "sub_1",
        "customer": customer,
        "status": "trialing",
        "trial_end": trial_end,
        "metadata": meta,
    }
    assert (await stripe_post(env, "customer.subscription.created", sub)).status_code == 200


async def add_call(env, tid: uuid.UUID, *, started: datetime, duration_s: int) -> None:
    async with tenant_session(tid, env["engine"]) as db:
        db.add(
            Call(
                tenant_id=tid,
                provider_call_id=f"call_{uuid.uuid4().hex}",
                direction="inbound",
                started_at=started,
                ended_at=started + timedelta(seconds=duration_s),
                duration_s=duration_s,
            )
        )


# --- signup --------------------------------------------------------------------------------------


async def test_clerk_signup_links_org_and_owner(env):
    org, user = f"org_{uuid.uuid4().hex[:10]}", f"user_{uuid.uuid4().hex}"
    auth = {"authorization": f"Bearer {clerk_token(user, org)}"}
    body = {"company_name": "Clerk Garage Co", "owner_name": "Cam Clerk", "owner_email": "cam@example.com"}
    assert (await env["http"].get("/v1/onboarding", headers=auth)).status_code == 403  # no company yet
    assert (await env["http"].post("/v1/signup", json=body)).status_code == 401
    no_org = {"authorization": f"Bearer {clerk_token(user, None)}"}
    assert (await env["http"].post("/v1/signup", json=body, headers=no_org)).status_code == 403
    r = await env["http"].post("/v1/signup", json=body, headers=auth)
    assert r.status_code == 201, r.text
    assert r.json()["token"] is None
    state = (await env["http"].get("/v1/onboarding", headers=auth)).json()
    assert state["tenant_status"] == "onboarding" and state["billing_status"] == "none"
    assert state["checklist"][0] == {**state["checklist"][0], "step": "account", "status": "done"}
    assert (await env["http"].get("/v1/me", headers=auth)).json()["role"] == "owner"
    assert (await env["http"].post("/v1/signup", json=body, headers=auth)).status_code == 409


async def test_signup_to_live_with_checkout_number_and_test_call(env):
    tid, auth = await dev_signup(env)
    d = env["deps"]
    first = await run_provisioning(d, tid)
    assert first["voice_agents"] == "done" and first["phone_number"] == "waiting"
    assert first["test_call"] == "waiting" and first["go_live"] == "waiting"
    assert "plan" in (await step_rows(env, tid))["phone_number"].note.lower()

    plans = (await env["http"].get("/v1/plans", headers=auth)).json()
    assert [p["code"] for p in plans] == ["tier1", "tier2", "tier3"]
    await pay(env, tid, auth)
    session = next(iter(env["stripe"].checkout_sessions.values()))
    assert session["mode"] == "subscription" and session["client_reference_id"] == str(tid)
    assert session["subscription_data"]["trial_period_days"] == 14
    assert session["line_items"][1] == {"price": "price_fake_tier2_minutes"}  # metered: no quantity
    t = await tenant(env, tid)
    assert t.billing_status == "trialing" and t.trial_ends_at is not None
    async with tenant_session(tid, env["engine"]) as db:
        assert (await db.get(Plan, t.plan_id)).code == "tier2"  # type: ignore[union-attr]

    second = await run_provisioning(d, tid)
    assert second["phone_number"] == "done" and second["sms"] == "waiting"
    assert second["widget"] == "done" and second["welcome_email"] == "done" and second["go_live"] == "waiting"
    assert d.email.sent[0].subject.startswith("Welcome to DoorDesk")  # type: ignore[attr-defined]
    number = next(iter(env["retell"].numbers))
    assert env["retell"].numbers[number].get("area_code") == 312  # from the business phone

    state = (
        await env["http"].post("/v1/onboarding/steps/number", json={"data": {"carrier": "att"}}, headers=auth)
    ).json()
    assert state["number"] == number and state["a2p_status"] == "pending"
    assert state["forwarding"]["all"] == f"*21*{number[2:]}#"
    vz = (await env["http"].get("/v1/onboarding/forwarding/verizon", headers=auth)).json()
    assert vz["all"] == f"*72{number[2:]}" and vz["cancel_all"] == "*73"

    await add_call(env, tid, started=env["now"] - timedelta(minutes=5), duration_s=45)
    third = await run_provisioning(d, tid)
    assert third["test_call"] == "done" and third["go_live"] == "done"
    t = await tenant(env, tid)
    assert t.status == "live" and t.live_at is not None
    # resumable: a further run changes nothing and creates no more agents or numbers
    agents = len(env["retell"].agents)
    await run_provisioning(d, tid)
    assert len(env["retell"].agents) == agents and len(env["retell"].numbers) == 1


async def test_failed_step_records_error_retries_and_resumes(env, monkeypatch):
    tid, auth = await dev_signup(env)
    d = env["deps"]
    real = env["retell"].create_agent
    calls = {"n": 0}

    async def flaky(body):
        calls["n"] += 1
        raise RuntimeError("retell down")

    monkeypatch.setattr(env["retell"], "create_agent", flaky)
    for attempt in range(1, MAX_ATTEMPTS):
        with pytest.raises(StepFailed):
            await run_provisioning(d, tid)
        row = (await step_rows(env, tid))["voice_agents"]
        assert row.status == "failed" and row.attempts == attempt and "retell down" in row.last_error
    assert await run_provisioning(d, tid) == {"account": "done", "voice_agents": "failed"}  # gave up
    assert await run_provisioning(d, tid) == {"account": "done", "voice_agents": "failed"}  # no more calls
    assert calls["n"] == MAX_ATTEMPTS

    monkeypatch.setattr(env["retell"], "create_agent", real)
    state = (await env["http"].post("/v1/onboarding/provisioning/retry", headers=auth)).json()
    assert next(s for s in state["checklist"] if s["step"] == "voice_agents")["status"] == "pending"
    out = await run_provisioning(d, tid)
    assert out["voice_agents"] == "done" and out["welcome_email"] == "done"


async def test_failing_welcome_email_does_not_block(env):
    tid, auth = await dev_signup(env)
    await pay(env, tid, auth, "tier1")

    class BrokenEmail(FakeEmail):
        async def send(self, msg):  # type: ignore[no-untyped-def]
            raise RuntimeError("ses: email address is not verified")

    d = ProvisionDeps(voice=env["deps"].voice, email=BrokenEmail())
    out = await run_provisioning(d, tid)  # no StepFailed: the email is optional
    assert out["welcome_email"] == "failed" and out["phone_number"] == "done"
    assert out["test_call"] == "waiting"
    again = await run_provisioning(d, tid)
    assert again["welcome_email"] == "failed" and again["test_call"] == "waiting"


async def test_number_purchase_needs_explicit_switch(env):
    tid, auth = await dev_signup(env)
    await pay(env, tid, auth, "tier1")
    live = env["settings"].model_copy(update={"USE_FAKES": False, "RETELL_BUY_NUMBERS": False})
    voice = dataclasses.replace(env["deps"].voice, settings=live, retell=FakeRetellAPI())
    out = await run_provisioning(ProvisionDeps(voice=voice, email=FakeEmail()), tid)
    assert out["phone_number"] == "waiting" and not voice.retell.numbers
    assert "RETELL_BUY_NUMBERS" in (await step_rows(env, tid))["phone_number"].note


async def test_number_cap_stops_purchases(env):
    tid, auth = await dev_signup(env)
    await pay(env, tid, auth, "tier1")
    live = env["settings"].model_copy(
        update={"USE_FAKES": False, "RETELL_BUY_NUMBERS": True, "RETELL_MAX_NUMBERS": 1}
    )
    retell = FakeRetellAPI()
    retell.numbers["+14155550100"] = {"phone_number": "+14155550100"}  # the account already holds one
    voice = dataclasses.replace(env["deps"].voice, settings=live, retell=retell)
    out = await run_provisioning(ProvisionDeps(voice=voice, email=FakeEmail()), tid)
    assert out["phone_number"] == "waiting" and len(retell.numbers) == 1
    assert "RETELL_MAX_NUMBERS" in (await step_rows(env, tid))["phone_number"].note
    # the cap allows the first number
    del retell.numbers["+14155550100"]
    await env["http"].post("/v1/onboarding/provisioning/retry", headers=auth)
    out = await run_provisioning(ProvisionDeps(voice=voice, email=FakeEmail()), tid)
    assert out["phone_number"] == "done" and len(retell.numbers) == 1


async def test_purchase_that_times_out_but_went_through_counts_as_done(env, monkeypatch):
    tid, auth = await dev_signup(env)
    await pay(env, tid, auth, "tier1")
    live = env["settings"].model_copy(
        update={"USE_FAKES": False, "RETELL_BUY_NUMBERS": True, "RETELL_MAX_NUMBERS": 1}
    )
    retell = FakeRetellAPI()
    real = retell.create_phone_number

    async def slow(body):  # type: ignore[no-untyped-def]
        await real(body)  # Retell buys and binds the number...
        raise httpx.ReadTimeout("")  # ...but the reply never arrives

    monkeypatch.setattr(retell, "create_phone_number", slow)
    voice = dataclasses.replace(env["deps"].voice, settings=live, retell=retell)
    out = await run_provisioning(ProvisionDeps(voice=voice, email=FakeEmail()), tid)
    assert out["phone_number"] == "done" and len(retell.numbers) == 1
    # a later run (e.g. Retry) keeps it and buys nothing
    out = await run_provisioning(ProvisionDeps(voice=voice, email=FakeEmail()), tid)
    assert out["phone_number"] == "done" and len(retell.numbers) == 1


async def test_retry_claims_own_number_left_unrecorded(env):
    tid, auth = await dev_signup(env)
    await pay(env, tid, auth, "tier1")
    live = env["settings"].model_copy(
        update={"USE_FAKES": False, "RETELL_BUY_NUMBERS": True, "RETELL_MAX_NUMBERS": 1}
    )
    retell = FakeRetellAPI()
    voice = dataclasses.replace(env["deps"].voice, settings=live, retell=retell)
    d = ProvisionDeps(voice=voice, email=FakeEmail())
    # agents exist (earlier run); the number was bought for them but never recorded here
    await run_provisioning(
        dataclasses.replace(
            d,
            voice=dataclasses.replace(voice, settings=live.model_copy(update={"RETELL_BUY_NUMBERS": False})),
        ),
        tid,
    )
    async with tenant_session(tid, env["engine"]) as db:
        from app.core.services import telephony

        fb = await telephony.fallback_agent(db)
    retell.numbers["+14155550199"] = {
        "phone_number": "+14155550199",
        "inbound_agents": [{"agent_id": fb.retell_agent_id, "weight": 1}],  # type: ignore[union-attr]
    }
    await env["http"].post("/v1/onboarding/provisioning/retry", headers=auth)
    out = await run_provisioning(d, tid)
    assert out["phone_number"] == "done" and list(retell.numbers) == ["+14155550199"]


async def test_adopts_unassigned_account_number_before_buying(env):
    tid, auth = await dev_signup(env)
    await pay(env, tid, auth, "tier1")
    live = env["settings"].model_copy(
        update={
            "USE_FAKES": False,
            "RETELL_BUY_NUMBERS": True,
            "RETELL_MAX_NUMBERS": 1,
            "RETELL_ADOPT_UNASSIGNED_NUMBERS": True,
        }
    )
    retell = FakeRetellAPI()
    retell.numbers["+14155550123"] = {"phone_number": "+14155550123"}  # bought by hand in Retell (KYC)
    voice = dataclasses.replace(env["deps"].voice, settings=live, retell=retell)
    out = await run_provisioning(ProvisionDeps(voice=voice, email=FakeEmail()), tid)
    assert out["phone_number"] == "done" and list(retell.numbers) == ["+14155550123"]  # nothing bought
    assert retell.numbers["+14155550123"]["inbound_agents"]  # now answered by this company's agent
    # a second company finds no spare number and the cap stops a purchase
    tid2, auth2 = await dev_signup(env)
    await pay(env, tid2, auth2, "tier1")
    out2 = await run_provisioning(ProvisionDeps(voice=voice, email=FakeEmail()), tid2)
    assert out2["phone_number"] == "waiting" and len(retell.numbers) == 1
    # move the number: the first company gives it up (kept in Retell), the second adopts it, nothing bought
    assert await unassign_number(voice, "+14155550123") == tid
    assert not retell.numbers["+14155550123"]["inbound_agents"]
    out3 = await run_provisioning(ProvisionDeps(voice=voice, email=FakeEmail()), tid2)
    assert out3["phone_number"] == "done" and list(retell.numbers) == ["+14155550123"]
    route = await resolve_number("+14155550123", env["deps"].voice.engine)
    assert route is not None and route.tenant_id == tid2


def test_fake_checkout_never_in_production(env):
    base = env["settings"].model_copy(update={"BILLING_BACKEND": "fake"})
    assert fake_checkout_allowed(base.model_copy(update={"ENV": Env.staging}))
    assert not fake_checkout_allowed(base.model_copy(update={"ENV": Env.production}))
    assert not fake_checkout_allowed(base.model_copy(update={"BILLING_BACKEND": "stripe"}))


async def test_webhook_signature_and_dedupe(env):
    tid, auth = await dev_signup(env)
    await env["http"].post("/v1/billing/checkout", json={"plan_code": "tier1"}, headers=auth)
    customer = (await tenant(env, tid)).stripe_customer_id
    assert (
        await stripe_post(env, "invoice.payment_failed", {"customer": customer}, secret="whsec_wrong")
    ).status_code == 400
    r = await env["http"].post(
        "/v1/webhooks/stripe", content=b"{}", headers={"content-type": "application/json"}
    )
    assert r.status_code == 400
    eid = f"evt_{uuid.uuid4().hex}"
    first = await stripe_post(
        env, "checkout.session.completed", {"customer": customer, "metadata": {"plan_code": "tier1"}}, eid
    )
    assert first.json() == {"ok": True, "handled": True}
    dup = await stripe_post(env, "checkout.session.completed", {"customer": customer}, eid)
    assert dup.json()["duplicate"] is True
    other = await stripe_post(env, "customer.created", {"customer": "cus_nobody"})
    assert other.json() == {"ok": True, "handled": False}


async def test_dunning_grace_then_paused_then_restored(env):
    tid, auth = await dev_signup(env)
    await pay(env, tid, auth, "tier1")
    async with tenant_session(tid, env["engine"]) as db:
        t = await db.get(Tenant, tid)
        t.status, t.live_at = "live", env["now"]  # type: ignore[union-attr]
    customer = (await tenant(env, tid)).stripe_customer_id
    await stripe_post(env, "invoice.payment_failed", {"customer": customer})
    t = await tenant(env, tid)
    assert t.billing_status == "past_due" and t.grace_until == env["now"] + timedelta(days=7)
    assert tid not in await billing_sweeps.dunning_sweep(
        env["now"] + timedelta(days=6), env["engine"], env["admin"]
    )
    assert (await tenant(env, tid)).status == "live"
    assert tid in await billing_sweeps.dunning_sweep(
        env["now"] + timedelta(days=8), env["engine"], env["admin"]
    )
    assert (await tenant(env, tid)).status == "paused"
    await stripe_post(env, "invoice.paid", {"customer": customer})
    t = await tenant(env, tid)
    assert (t.status, t.billing_status, t.grace_until) == ("live", "active", None)
    await stripe_post(
        env, "customer.subscription.deleted", {"id": "sub_1", "customer": customer, "status": "canceled"}
    )
    t = await tenant(env, tid)
    assert (t.status, t.billing_status) == ("paused", "canceled")
    # billing page shows it
    b = (await env["http"].get("/v1/billing", headers=auth)).json()
    assert b["billing_status"] == "canceled"


async def test_daily_minutes_reported_once(env):
    tid, auth = await dev_signup(env)
    await pay(env, tid, auth, "tier1")
    day = date(2026, 12, 1)
    noon = datetime(2026, 12, 1, 12, tzinfo=UTC)
    await add_call(env, tid, started=noon, duration_s=61)  # 2 minutes
    await add_call(env, tid, started=noon + timedelta(hours=1), duration_s=30)  # 1 minute
    await add_call(env, tid, started=noon + timedelta(days=1), duration_s=600)  # other day
    for _ in range(2):
        sent = await billing_sweeps.report_usage_all(
            env["stripe"], env["settings"], day, env["engine"], env["admin"]
        )
        assert sent[tid] == 3
    ident = f"minutes-{tid}-2026-12-01"
    assert env["stripe"].meter_events[ident]["payload"]["value"] == "3"
    assert env["stripe"].meter_events[ident]["event_name"] == "doordesk_minutes"


async def test_plan_limits_and_portal(env):
    tid, auth = await dev_signup(env)
    assert (await env["http"].post("/v1/billing/portal", headers=auth)).status_code == 422
    async with tenant_session(tid, env["engine"]) as db:
        t = await db.get(Tenant, tid)
        assert t is not None
        assert (await billing.features(db, t))["voice"] is True  # tier1 defaults before a plan
        plan = await billing.plan_by_code(db, "tier1")
        t.plan_id = plan.id  # type: ignore[union-attr]
        for i in range(4):  # owner + 4 = the tier1 limit of 5
            db.add(User(tenant_id=tid, name=f"Office {i}", role="office"))
    r = await env["http"].post("/v1/users", json={"name": "One Too Many", "role": "office"}, headers=auth)
    assert r.status_code == 402 and r.json()["error"]["code"] == "plan_limit"
    await env["http"].post("/v1/billing/checkout", json={"plan_code": "tier1"}, headers=auth)
    portal = (await env["http"].post("/v1/billing/portal", headers=auth)).json()
    assert portal["url"].startswith("https://portal.fake/")


async def test_dev_checkout_shortcut_and_wizard_steps(env):
    _, auth = await dev_signup(env)
    assert (await env["http"].post("/v1/dev/billing/complete-checkout", headers=auth)).status_code == 422
    await env["http"].post("/v1/billing/checkout", json={"plan_code": "tier3"}, headers=auth)
    state = (await env["http"].post("/v1/dev/billing/complete-checkout", headers=auth)).json()
    assert state["billing_status"] == "trialing" and "plan" in state["completed"]
    state = (await env["http"].post("/v1/onboarding/steps/company", json={}, headers=auth)).json()
    assert state["completed"] == ["account", "company", "plan"]
    bad = await env["http"].post("/v1/onboarding/steps/nope", json={}, headers=auth)
    assert bad.status_code == 422
    r = await env["http"].get("/v1/onboarding/forwarding/att", headers=auth)
    assert r.status_code == 422  # number not ready yet


async def test_signup_sets_starting_hours_and_owner_cell(env):
    _tid, auth = await dev_signup(env, owner_phone="+91 98765 43210")
    hours = (await env["http"].get("/v1/business-hours", headers=auth)).json()
    assert [h["weekday"] for h in hours] == [0, 1, 2, 3, 4, 5]
    users = (await env["http"].get("/v1/users", headers=auth)).json()["items"]
    assert [u["phone"] for u in users if u["role"] == "owner"] == ["+919876543210"]
    bad = await env["http"].post(
        "/v1/dev/signup", json={"company_name": "TZ Doors", "owner_name": "O", "timezone": "Nowhere/Land"}
    )
    assert bad.status_code == 422
