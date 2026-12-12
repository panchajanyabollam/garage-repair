"""Core API v1 end to end over HTTP (ASGI), against real Postgres with RLS."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app.core.auth.service_tokens import issue_service_token
from app.core.config.effective import MemoryConfigCache
from app.core.db.session import tenant_session
from app.core.events.relay import relay_once
from app.core.models import Job, OutboxEvent, PhoneVerification
from app.core.services.holds import MemoryHoldStore
from app.core.services.tenants import create_tenant
from app.main_api import create_app
from app.workers.queue import MemoryQueue

pytestmark = pytest.mark.integration

ALL_WEEK = [{"weekday": d, "open_time": "07:00", "close_time": "19:00"} for d in range(7)]


@pytest.fixture
async def tenant_id(app_engine):
    tid = uuid.uuid4()
    async with tenant_session(tid, app_engine) as db:
        await create_tenant(db, tenant_id=tid, name="API Co", slug=f"api-{tid.hex}", business_shape="team")
    return tid


@pytest.fixture
async def client(app_engine, settings, tenant_id):
    app = create_app(
        settings, health_checks={}, config_cache=MemoryConfigCache(), hold_store=MemoryHoldStore()
    )
    app.state.db_engine = app_engine
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t", headers={"x-tenant-id": str(tenant_id)}
    ) as c:
        r = await c.put("/v1/business-hours", json=ALL_WEEK)
        assert r.status_code == 200, r.text
        yield c


def booking_body(window_start, token, phone="+15550001111"):
    return {
        "customer_name": "Maria Lopez",
        "phone": phone,
        "address": {"line1": "12 Oak St"},
        "problem_description": "opener dead",
        "job_type": "opener_repair",
        "urgency": "routine",
        "window_start": window_start,
        "hold_token": token,
        "attributes": {"door_size": "single"},
    }


async def test_people_hours_holidays_oncall(client):
    u = await client.post("/v1/users", json={"name": "Olivia", "role": "office", "email": "o@x.example"})
    assert u.status_code == 201
    assert (await client.post("/v1/users", json={"name": "X", "role": "boss"})).status_code == 422
    t = (
        await client.post(
            "/v1/technicians", json={"name": "Dave", "phone": "+15550100001", "skills": ["springs"]}
        )
    ).json()
    assert (await client.patch(f"/v1/technicians/{t['id']}", json={"color": "#f00"})).json()[
        "color"
    ] == "#f00"
    assert (await client.get("/v1/oncall/current")).json()["ring_list"] == []
    r = await client.post("/v1/oncall/toggle", json={"technician_id": t["id"], "on": True})
    assert [x["name"] for x in r.json()["ring_list"]] == ["Dave"]
    r = await client.post("/v1/oncall/toggle", json={"technician_id": t["id"], "on": False})
    assert r.json()["ring_list"] == []
    now = datetime.now(UTC)
    r = await client.post(
        "/v1/oncall/schedule",
        json={
            "technician_id": t["id"],
            "starts_at": now.isoformat(),
            "ends_at": (now + timedelta(days=1)).isoformat(),
        },
    )
    assert r.status_code == 201
    assert len((await client.get("/v1/oncall/current")).json()["ring_list"]) == 1
    assert len((await client.get("/v1/business-hours")).json()) == 7
    h = await client.post("/v1/holidays", json={"date": "2030-12-25", "label": "Christmas"})
    assert h.status_code == 201
    assert (await client.post("/v1/holidays", json={"date": "2030-12-25", "label": "dup"})).status_code == 422
    assert (await client.delete(f"/v1/holidays/{h.json()['id']}")).status_code == 204
    bad = await client.put(
        "/v1/business-hours", json=[{"weekday": 0, "open_time": "18:00", "close_time": "07:00"}]
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid"


async def test_contacts_conversations_calls_callbacks(client):
    c = (await client.post("/v1/contacts", json={"phone": "555 000 4444", "name": "Rosa"})).json()
    assert c["phones"] == ["+15550004444"]
    assert (await client.get("/v1/contacts", params={"phone": "(555) 000-4444"})).json()["items"][0][
        "id"
    ] == c["id"]
    conv = (await client.post("/v1/conversations", json={"channel": "voice", "contact_id": c["id"]})).json()
    r = await client.post(
        f"/v1/conversations/{conv['id']}/interactions",
        json={"direction": "inbound", "content": {"type": "text", "text": "hola"}},
    )
    assert r.status_code == 201
    assert len((await client.get(f"/v1/conversations/{conv['id']}/interactions")).json()) == 1
    call = (
        await client.post(
            "/v1/calls",
            json={
                "provider_call_id": f"call_{uuid.uuid4().hex}",
                "direction": "inbound",
                "conversation_id": conv["id"],
            },
        )
    ).json()
    r = await client.patch(
        f"/v1/calls/{call['id']}",
        json={"ended_at": datetime.now(UTC).isoformat(), "outcome": "callback", "summary": "wants a quote"},
    )
    assert r.json()["outcome"] == "callback"
    cb = (
        await client.post(
            "/v1/callbacks",
            json={"phone": "+15550004444", "reason": "quote", "preferred_time_text": "tomorrow pm"},
        )
    ).json()
    assert cb["status"] == "open"
    assert (await client.patch(f"/v1/callbacks/{cb['id']}", json={"status": "done"})).json()[
        "status"
    ] == "done"
    assert (await client.get(f"/v1/calls/{uuid.uuid4()}")).status_code == 404


async def test_availability_booking_job_lifecycle(client):
    avail = (await client.get("/v1/availability")).json()
    w = avail["windows"][0]
    assert w["hold_token"]
    r = await client.post("/v1/bookings", json=booking_body(w["window_start"], w["hold_token"]))
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["status"] == "scheduled" and job["estimated_value_cents"] == 22000
    # reusing a spent hold is refused
    again = await client.post(
        "/v1/bookings", json=booking_body(w["window_start"], w["hold_token"], "+15550009999")
    )
    assert again.status_code == 409 and again.json()["error"]["code"] == "hold_invalid"
    r = await client.patch(f"/v1/jobs/{job['id']}", json={"status": "completed"})
    assert r.status_code == 200 and r.json()["completed_at"]
    assert (await client.patch(f"/v1/jobs/{job['id']}", json={"status": "scheduled"})).status_code == 422
    assert (await client.get("/v1/availability", params={"urgency": "safety"})).status_code == 422


async def test_cursor_pagination(client):
    for i in range(5):
        await client.post("/v1/contacts", json={"phone": f"+1555300{i:04d}"})
    first = (await client.get("/v1/contacts", params={"limit": 2})).json()
    second = (await client.get("/v1/contacts", params={"limit": 2, "cursor": first["next_cursor"]})).json()
    assert len(first["items"]) == 2 and len(second["items"]) == 2
    assert not {x["id"] for x in first["items"]} & {x["id"] for x in second["items"]}


async def test_idempotency_key_replays_and_rejects_mismatch(client, app_engine, tenant_id):
    w = (await client.get("/v1/availability")).json()["windows"][0]
    body = booking_body(w["window_start"], w["hold_token"])
    h = {"idempotency-key": "book-1"}
    first = await client.post("/v1/bookings", json=body, headers=h)
    second = await client.post("/v1/bookings", json=body, headers=h)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json() and second.headers["idempotent-replayed"] == "true"
    other = await client.post("/v1/bookings", json={**body, "phone": "+15550002222"}, headers=h)
    assert other.status_code == 422
    async with tenant_session(tenant_id, app_engine) as db:
        assert len((await db.scalars(select(Job))).all()) == 1


async def test_idempotency_under_concurrency(client, app_engine, tenant_id):
    body = {"phone": "+15550007777", "reason": "call me", "urgency": "routine"}
    h = {"idempotency-key": "cb-concurrent"}
    rs = await asyncio.gather(*(client.post("/v1/callbacks", json=body, headers=h) for _ in range(8)))
    ok = [r for r in rs if r.status_code == 201]
    assert ok and len({r.json()["id"] for r in ok}) == 1
    assert all(r.status_code in (201, 409) for r in rs)


async def test_agent_tools_need_a_service_token(client, settings, tenant_id):
    assert (await client.get("/v1/agent/context")).status_code == 403  # dev header is not enough
    token = issue_service_token(settings, tenant_id, "agent:test", {"agent"})
    auth = {"authorization": f"Bearer {token}", "x-tenant-id": ""}
    ctx = (await client.get("/v1/agent/context", headers=auth)).json()
    assert ctx["company_name"] == "API Co" and "broken_spring" in ctx["job_types"]
    avail = (
        await client.post("/v1/agent/check_availability", json={"urgency": "routine"}, headers=auth)
    ).json()
    w = avail["windows"][0]
    r = await client.post(
        "/v1/agent/create_booking", json=booking_body(w["window_start"], w["hold_token"]), headers=auth
    )
    assert r.status_code == 201 and "to" in r.json()["window"]
    found = (
        await client.post("/v1/agent/lookup_contact", json={"phone": "555-000-1111"}, headers=auth)
    ).json()
    assert found["found"] and found["upcoming_jobs"][0]["job_id"]
    worker = issue_service_token(settings, tenant_id, "worker:x", {"worker"})
    assert (
        await client.get("/v1/agent/context", headers={"authorization": f"Bearer {worker}"})
    ).status_code == 403
    bad = await client.get("/v1/agent/context", headers={"authorization": "Bearer nope"})
    assert bad.status_code == 401


async def test_service_token_tenant_wins_and_cannot_cross_tenants(client, settings, app_engine):
    other = uuid.uuid4()
    async with tenant_session(other, app_engine) as db:
        await create_tenant(
            db, tenant_id=other, name="Other Co", slug=f"o-{other.hex}", business_shape="solo"
        )
    token = issue_service_token(settings, other, "agent:test", {"agent"})
    ctx = (await client.get("/v1/agent/context", headers={"authorization": f"Bearer {token}"})).json()
    assert ctx["company_name"] == "Other Co"  # token's tenant, not the dev header's


async def test_outbox_relay_moves_events_to_queues(client, admin_engine, app_engine, tenant_id):
    await client.post("/v1/callbacks", json={"phone": "+15550008888", "reason": "x"})
    queue = MemoryQueue()
    moved = 0
    for _ in range(20):  # other tests' events may be pending too
        n = await relay_once(admin_engine, queue)
        moved += n
        if n == 0:
            break
    assert moved >= 1
    msgs = []
    while True:
        batch = await queue.receive("notifier", block_ms=10)
        if not batch:
            break
        msgs += batch
    mine = [m for m in msgs if m.body["tenant_id"] == str(tenant_id) and m.body["type"] == "callback.created"]
    assert len(mine) == 1
    async with tenant_session(tenant_id, app_engine) as db:
        pending = (await db.scalars(select(OutboxEvent).where(OutboxEvent.published_at.is_(None)))).all()
        assert pending == []


async def test_openapi_is_served_under_v1(client):
    spec = (await client.get("/v1/openapi.json")).json()
    for path in ("/v1/bookings", "/v1/availability", "/v1/agent/create_booking", "/v1/oncall/current"):
        assert path in spec["paths"]


async def _verified(tenant_id, engine, *phones: str) -> None:
    now = datetime.now(UTC)
    async with tenant_session(tenant_id, engine) as db:
        for e164 in phones:
            db.add(
                PhoneVerification(
                    tenant_id=tenant_id,
                    e164=e164,
                    code_hash="t",
                    status="verified",
                    attempts=0,
                    expires_at=now,
                    verified_at=now,
                )
            )


async def test_emergency_ring_list_falls_back_to_owner(client, settings, tenant_id, app_engine):
    """A new company has nobody on call: emergencies ring the owner's cell (transfer_policy.ring_sequence)."""
    auth = {"authorization": f"Bearer {issue_service_token(settings, tenant_id, 'agent:test', {'agent'})}"}
    owner = (await client.post("/v1/users", json={"name": "Olga Owner", "role": "owner"})).json()
    assert (await client.get("/v1/agent/oncall", headers=auth)).json()["ring_list"] == []
    assert not (await client.get("/v1/agent/context", headers=auth)).json()["oncall_available"]

    r = await client.patch(f"/v1/users/{owner['id']}", json={"phone": "+91 98765 43210"})
    assert r.status_code == 200 and r.json()["phone"] == "+919876543210"
    assert (await client.patch(f"/v1/users/{owner['id']}", json={"phone": "12"})).status_code == 422
    await client.patch(f"/v1/users/{owner['id']}", json={"phone": "(312) 555-0177"})
    # An unverified number is never rung: a typo must not send emergencies to a stranger.
    assert (await client.get("/v1/agent/oncall", headers=auth)).json()["ring_list"] == []
    await _verified(tenant_id, app_engine, "+13125550177", "+15550100001")
    ring = (await client.get("/v1/agent/oncall", headers=auth)).json()["ring_list"]
    assert [(x["name"], x["phone"], x["role"]) for x in ring] == [("Olga Owner", "+13125550177", "owner")]
    assert (await client.get("/v1/agent/context", headers=auth)).json()["oncall_available"]

    t = (await client.post("/v1/technicians", json={"name": "Dave", "phone": "+15550100001"})).json()
    await client.post("/v1/oncall/toggle", json={"technician_id": t["id"], "on": True})
    ring = (await client.get("/v1/agent/oncall", headers=auth)).json()["ring_list"]
    assert [x["name"] for x in ring] == ["Dave", "Olga Owner"]  # on-call first, then the owner

    r = await client.patch(f"/v1/users/{owner['id']}", json={"phone": ""})
    assert r.json()["phone"] is None


async def test_company_without_hours_still_books_and_timezone_is_validated(client, settings, tenant_id):
    """Hours never set: default hours apply, so the AI can still offer windows. Bad zones are refused."""
    auth = {"authorization": f"Bearer {issue_service_token(settings, tenant_id, 'agent:test', {'agent'})}"}
    assert (await client.put("/v1/business-hours", json=[])).status_code == 200
    avail = await client.post("/v1/agent/check_availability", json={"urgency": "routine"}, headers=auth)
    assert avail.status_code == 200 and avail.json()["windows"], avail.text
    bad = await client.patch("/v1/settings", json={"timezone": "Mars/Olympus"})
    assert bad.status_code == 422
    ok = await client.patch("/v1/settings", json={"timezone": "America/Denver"})
    assert ok.status_code == 200
    assert (await client.get("/v1/tenants/me")).json()["timezone"] == "America/Denver"
