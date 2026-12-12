"""Phase 6 server side: sign-in (Clerk session tokens, dev login), roles enforced by the API, technician
endpoints, signed recording links, billing visibility, live updates, and tenant isolation for users."""

from __future__ import annotations

import asyncio
import copy
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from sqlalchemy import select

from app.core.auth import dev_session
from app.core.auth.clerk import ClerkVerifier
from app.core.auth.resolvers import default_resolvers
from app.core.config.effective import MemoryConfigCache
from app.core.db.session import tenant_session
from app.core.models import Call, Contact, Job, Technician, Tenant, User
from app.core.seed import DEMO_TENANTS, seed_tenant
from app.core.services.holds import MemoryHoldStore
from app.integrations.fakes.messaging import FakeBlobStore
from app.main_api import create_app
from app.settings import Env

ISSUER = "https://clerk.doordesk.test"
ORIGIN = "http://localhost:3000"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PUBLIC_PEM = (
    KEY.public_key()
    .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    .decode()
)


def clerk_token(sub: str, org: str | None, **extra: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "sub": sub,
        "iss": ISSUER,
        "iat": now,
        "nbf": now - 5,
        "exp": now + 60,
        "azp": ORIGIN,
        "sid": "sess_1",
        "v": 2,
    }
    if org:
        claims["o"] = {"id": org, "rol": "admin", "slg": "acme"}
    claims.update(extra)
    return jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "ins_test"})


class Co:
    def __init__(self, tid: uuid.UUID, org: str, users: dict[str, User], techs: dict[str, Technician]):
        self.tid, self.org, self.users, self.techs = tid, org, users, techs


async def make_company(app_engine) -> Co:
    spec = copy.deepcopy(DEMO_TENANTS[0])
    tid = uuid.uuid4()
    spec["slug"] = f"auth-{tid.hex[:12]}"
    for u in spec["users"]:
        u["email"] = u["email"].replace("@", f"+{tid.hex[:6]}@")
    for t in spec["techs"]:
        t["user_email"] = t["user_email"].replace("@", f"+{tid.hex[:6]}@")
    await seed_tenant(spec, app_engine, tenant_id=tid)
    org = f"org_{tid.hex[:10]}"
    async with tenant_session(tid, app_engine) as db:
        (await db.get(Tenant, tid)).clerk_org_id = org  # type: ignore[union-attr]
        users = {}
        for u in (await db.scalars(select(User))).all():
            u.clerk_user_id = f"user_{u.id.hex}"
            users[u.name.split()[0].lower()] = u
        techs = {t.name.split()[0].lower(): t for t in (await db.scalars(select(Technician))).all()}
    return Co(tid, org, users, techs)


@pytest.fixture
async def env(live_settings, app_engine):
    settings = live_settings.model_copy(
        update={
            "ENV": Env.test,
            "RECORDING_URLS": "proxy",
            "CLERK_ISSUER": ISSUER,
            "CLERK_AUTHORIZED_PARTIES": [ORIGIN],
            "AUTH_DEV_LOGIN": True,
        }
    )
    verifier = ClerkVerifier(issuer=ISSUER, public_key=PUBLIC_PEM, authorized_parties=[ORIGIN])
    now = datetime.now(UTC)
    app = create_app(
        settings,
        health_checks={},
        config_cache=MemoryConfigCache(),
        hold_store=MemoryHoldStore(),
        tenant_resolvers=default_resolvers(settings, verifier),
        clock=lambda: now,
    )
    app.state.db_engine = app_engine
    app.state.blobs = FakeBlobStore()
    a, b = await make_company(app_engine), await make_company(app_engine)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")  # type: ignore[arg-type]
    yield {"app": app, "a": a, "b": b, "http": client, "settings": settings, "now": now, "engine": app_engine}
    await client.aclose()


def as_user(co: Co, who: str) -> dict[str, str]:
    u = co.users[who]
    return {"authorization": f"Bearer {clerk_token(u.clerk_user_id, co.org)}"}  # type: ignore[arg-type]


async def add_job(env, co: Co, tech: str | None, *, start: datetime | None = None) -> uuid.UUID:
    start = start or env["now"]  # "now" is always inside today; now+2h can cross local midnight
    async with tenant_session(co.tid, env["engine"]) as db:
        c = Contact(tenant_id=co.tid, name="Maria Lopez", phones=["+15550001111"])
        db.add(c)
        await db.flush()
        job = Job(
            tenant_id=co.tid,
            contact_id=c.id,
            job_type="opener_repair",
            urgency="routine",
            status="scheduled",
            address={"line1": "12 Oak St", "city": "Springfield"},
            window_start=start,
            window_end=start + timedelta(hours=2),
            source="call",
            technician_id=co.techs[tech].id if tech else None,
            estimated_value_cents=25_000,
        )
        db.add(job)
        await db.flush()
        return job.id


async def add_call(env, co: Co, *, recording: bool = True) -> uuid.UUID:
    async with tenant_session(co.tid, env["engine"]) as db:
        call = Call(
            tenant_id=co.tid,
            provider_call_id=f"call_{uuid.uuid4().hex}",
            direction="inbound",
            from_e164="+15550001111",
            to_e164="+13125550000",
            outcome="booked",
            triage_level="routine",
            summary="Booked: Maria Lopez.",
            transcript=[{"role": "user", "text": "hi"}],
            duration_s=95,
        )
        db.add(call)
        await db.flush()
        if recording:
            call.recording_s3_key = f"tenants/{co.tid}/recordings/{call.id}.wav"
            await env["app"].state.blobs.put(call.recording_s3_key, b"RIFFdemo", "audio/wav")
        return call.id


# --- sign-in ---------------------------------------------------------------------------------------------


async def test_clerk_session_signs_in_with_db_role(env):
    a, http = env["a"], env["http"]
    r = await http.get("/v1/me", headers=as_user(a, "olivia"))
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "office" and r.json()["tenant"]["id"] == str(a.tid)
    r = await http.get("/v1/me", headers=as_user(a, "dave"))
    assert r.json()["role"] == "technician" and r.json()["technician_id"] == str(a.techs["dave"].id)
    # same-origin requests carry the token in the __session cookie
    tok = clerk_token(a.users["alice"].clerk_user_id, a.org)  # type: ignore[arg-type]
    r = await http.get("/v1/me", cookies={"__session": tok})
    assert r.json()["role"] == "owner"


@pytest.mark.parametrize(
    ("claims", "status"),
    [
        ({"azp": "https://evil.example"}, 401),
        ({"exp": int(time.time()) - 60}, 401),
        ({"sts": "pending"}, 401),
        ({"iss": "https://other.clerk.test"}, 401),
    ],
)
async def test_bad_clerk_tokens_are_refused(env, claims, status):
    a = env["a"]
    tok = clerk_token(a.users["alice"].clerk_user_id, a.org, **claims)  # type: ignore[arg-type]
    r = await env["http"].get("/v1/me", headers={"authorization": f"Bearer {tok}"})
    assert r.status_code == status, r.text


async def test_clerk_needs_known_org_and_user(env):
    a, http = env["a"], env["http"]
    no_org = clerk_token(a.users["alice"].clerk_user_id, None)  # type: ignore[arg-type]
    assert (await http.get("/v1/me", headers={"authorization": f"Bearer {no_org}"})).status_code == 403
    stranger = clerk_token("user_nobody", a.org)
    assert (await http.get("/v1/me", headers={"authorization": f"Bearer {stranger}"})).status_code == 403
    other_org = clerk_token(a.users["alice"].clerk_user_id, "org_unknown")  # type: ignore[arg-type]
    assert (await http.get("/v1/me", headers={"authorization": f"Bearer {other_org}"})).status_code == 403
    forged = jwt.encode(
        {"sub": "x", "o": {"id": a.org}, "exp": time.time() + 60},
        rsa.generate_private_key(public_exponent=65537, key_size=2048),
        algorithm="RS256",
    )
    assert (await http.get("/v1/me", headers={"authorization": f"Bearer {forged}"})).status_code == 401


async def test_dev_login(env):
    http = env["http"]
    logins = (await http.get("/v1/dev/logins")).json()
    owner = next(x for x in logins if x["role"] == "owner" and x["tenant_name"] == "Acme Garage Doors")
    tok = (
        await http.post(
            "/v1/dev/session", json={"tenant_id": owner["tenant_id"], "user_id": owner["user_id"]}
        )
    ).json()["token"]
    me = (await http.get("/v1/me", headers={"authorization": f"Bearer {tok}"})).json()
    assert me["role"] == "owner" and me["name"] == owner["name"]
    # a dev token is worthless once deployed
    staging = env["settings"].model_copy(update={"ENV": Env.staging})
    with pytest.raises(HTTPException):
        dev_session.verify(staging, tok)


# --- roles -----------------------------------------------------------------------------------------------


async def test_office_cannot_see_billing_and_tech_cannot_see_office_pages(env):
    a, http = env["a"], env["http"]
    assert (await http.get("/v1/billing", headers=as_user(a, "alice"))).status_code == 200
    assert (await http.get("/v1/billing", headers=as_user(a, "olivia"))).status_code == 403
    assert (await http.get("/v1/calls", headers=as_user(a, "olivia"))).status_code == 200
    for path in ("/v1/calls", "/v1/jobs", "/v1/contacts", "/v1/home", "/v1/billing", "/v1/settings"):
        assert (await http.get(path, headers=as_user(a, "dave"))).status_code == 403, path
    r = await http.post(
        "/v1/users",
        headers=as_user(a, "olivia"),
        json={"name": "X", "role": "office", "email": "x@example.com"},
    )
    assert r.status_code == 403


async def test_technician_day(env):
    a, http = env["a"], env["http"]
    mine = await add_job(env, a, "dave")
    theirs = await add_job(env, a, "rosa")
    jobs = (await http.get("/v1/tech/jobs", headers=as_user(a, "dave"))).json()
    assert [j["id"] for j in jobs] == [str(mine)]
    assert jobs[0]["customer_name"] == "Maria Lopez" and "google.com/maps" in jobs[0]["maps_url"]
    h = as_user(a, "dave")
    assert (
        await http.post(f"/v1/tech/jobs/{theirs}/status", headers=h, json={"status": "dispatched"})
    ).status_code == 404
    for status in ("dispatched", "in_progress"):
        r = await http.post(f"/v1/tech/jobs/{mine}/status", headers=h, json={"status": status})
        assert r.status_code == 200 and r.json()["status"] == status, r.text
    r = await http.post(
        f"/v1/tech/jobs/{mine}/status",
        headers=h,
        json={"status": "completed", "invoiced_value_cents": 32_000},
    )
    assert r.json()["status"] == "completed" and r.json()["invoiced_value_cents"] == 32_000
    # on-call switch
    assert (await http.post("/v1/tech/oncall", headers=as_user(a, "rosa"), json={"on": True})).json() == {
        "on_call": True
    }
    assert (await http.get("/v1/tech/oncall", headers=as_user(a, "rosa"))).json() == {"on_call": True}
    assert (await http.post("/v1/tech/oncall", headers=as_user(a, "rosa"), json={"on": False})).json() == {
        "on_call": False
    }
    # office can't use the tech app (not a technician)
    assert (await http.get("/v1/tech/jobs", headers=as_user(a, "olivia"))).status_code == 403


async def test_owner_assigns_tech_and_home_counts(env):
    a, http = env["a"], env["http"]
    job = await add_job(env, a, None)
    await add_call(env, a)
    r = await http.patch(
        f"/v1/jobs/{job}",
        headers=as_user(a, "olivia"),
        json={"technician_id": str(a.techs["rosa"].id), "notes": "Gate code 1234"},
    )
    assert r.status_code == 200 and r.json()["technician_id"] == str(a.techs["rosa"].id)
    assert [j["id"] for j in (await http.get("/v1/tech/jobs", headers=as_user(a, "rosa"))).json()] == [
        str(job)
    ]
    home = (await http.get("/v1/home", headers=as_user(a, "alice"))).json()
    assert home["calls_today"] >= 1 and home["visits_today"] >= 1 and home["recent_calls"]


# --- recordings, isolation, live updates -----------------------------------------------------------------


async def test_recording_link_is_signed_and_short_lived(env):
    a, b, http = env["a"], env["b"], env["http"]
    call = await add_call(env, a)
    link = (await http.get(f"/v1/calls/{call}/recording", headers=as_user(a, "olivia"))).json()
    assert link["url"].startswith("/v1/recordings/")
    audio = await http.get(link["url"])
    assert audio.status_code == 200 and audio.content == b"RIFFdemo"
    assert (await http.get(link["url"][:-3] + "abc")).status_code == 403
    # a link minted for tenant B can't reach tenant A's files
    forged = jwt.encode(
        {
            "tid": str(b.tid),
            "key": f"tenants/{a.tid}/recordings/{call}.wav",
            "exp": int(time.time()) + 60,
            "aud": "doordesk-recording",
        },
        env["settings"].SERVICE_TOKEN_SECRET.get_secret_value(),
        algorithm="HS256",
    )
    assert (await http.get(f"/v1/recordings/{forged}")).status_code == 403
    nothing = await add_call(env, a, recording=False)
    assert (await http.get(f"/v1/calls/{nothing}/recording", headers=as_user(a, "alice"))).status_code == 404


async def test_tenant_b_sees_nothing_of_a(env):
    a, b, http = env["a"], env["b"], env["http"]
    call = await add_call(env, a)
    job = await add_job(env, a, "dave")
    hb = as_user(b, "alice")
    assert (await http.get(f"/v1/calls/{call}", headers=hb)).status_code == 404
    assert (await http.get(f"/v1/jobs/{job}", headers=hb)).status_code == 404
    assert str(call) not in (await http.get("/v1/calls", headers=hb)).text
    assert (await http.get(f"/v1/calls/{call}/recording", headers=hb)).status_code == 404
    assert (await http.patch(f"/v1/jobs/{job}", headers=hb, json={"notes": "x"})).status_code == 404
    assert (
        await http.post(
            f"/v1/tech/jobs/{job}/status", headers=as_user(b, "dave"), json={"status": "dispatched"}
        )
    ).status_code == 404


async def test_live_updates_stream(env):
    a, http = env["a"], env["http"]
    job = await add_job(env, a, "dave")
    tok = clerk_token(a.users["olivia"].clerk_user_id, a.org)  # type: ignore[arg-type]

    async def listen() -> str:
        r = await http.get(f"/v1/events/stream?max_s=2.5&access_token={tok}")
        return r.text

    task = asyncio.create_task(listen())
    await asyncio.sleep(0.6)
    await http.patch(f"/v1/jobs/{job}", headers=as_user(a, "alice"), json={"notes": "Bring springs"})
    body = await task
    assert "event: job.updated" in body and str(job) in body, body
    # the query-string token works only on the stream path
    assert (await http.get(f"/v1/me?access_token={tok}")).status_code == 401
