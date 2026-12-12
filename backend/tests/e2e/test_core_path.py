"""The core path, end to end (BUILD_SPEC 18.4), with fakes for Retell, the model, email and SMS:

inbound call → WebSocket booking → call_ended + call_analyzed → outbox relay → summarizer, notifier,
usage meter, recordings → the job and summary are visible through the API and the owner got the summary.
An emergency whose transfer drops ends with exactly one urgent alert per channel, however many events
report it. Every component of the call's cost has a row.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import update

from app.core.db.session import tenant_session
from app.core.events.relay import relay_once
from app.core.models import Call, Notification, PhoneNumber, UsageCost
from app.integrations.fakes.messaging import FakeBlobStore, FakeEmail, FakeSms
from app.integrations.messaging.sms_senders import NoSms
from app.workers.idempotency import once
from app.workers.postcall import HANDLERS, PostCallDeps, notify_booking, send_due_reminders
from app.workers.queue import MemoryQueue
from tests.conversations.test_voice_retell import Voice, _event, voice_world

POSTCALL_QUEUES = ("summarizer", "notifier", "usage_meter", "recordings")


def _recording(req: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=b"RIFF....WAVE", headers={"content-type": "audio/wav"})


def postcall_deps(v: Voice, admin_engine) -> PostCallDeps:
    return PostCallDeps(
        settings=v.deps.settings,
        email=FakeEmail(),
        staff_sms=FakeSms(),
        customer_sms=FakeSms(require_from=True),
        blobs=FakeBlobStore(),
        engine=v.deps.engine,
        admin_engine=admin_engine,
        http=httpx.AsyncClient(transport=httpx.MockTransport(_recording)),
        clock=v.deps.now,
    )


async def pump(v: Voice, d: PostCallDeps, admin_engine, queue: MemoryQueue, rounds: int = 6) -> list[str]:
    """Relay the outbox and run the post-call consumers until nothing new arrives. Other tenants' events
    (from earlier tests) are acked and ignored."""
    handled: list[str] = []
    for _ in range(rounds):
        await relay_once(admin_engine, queue, batch=500)
        progressed = False
        for name in POSTCALL_QUEUES:
            while batch := await queue.receive(name, 0):
                m = batch[0]
                if m.body["tenant_id"] == str(v.tid):
                    await once(name, m, lambda m=m, name=name: HANDLERS[name](d, m), d.engine)
                    handled.append(f"{name}:{m.body['type']}")
                    progressed = True
                await queue.ack(m)
        if not progressed:
            break
    return handled


async def _rows(v: Voice, model: Any, *where: Any) -> list[Any]:
    return await v.rows(model, *where)


async def test_booking_call_reaches_owner_and_dashboard(settings, app_engine, admin_engine):
    v = await voice_world(settings, app_engine)
    d = postcall_deps(v, admin_engine)
    queue = MemoryQueue()
    try:
        async with tenant_session(v.tid, app_engine) as db:  # A2P approved: the number may text customers
            await db.execute(update(PhoneNumber).values(a2p_status="approved"))
        call_id, fake, _ = await v.call(
            [
                "Hi, my garage door opener stopped working, the door won't move with the remote but I can open it "
                "by hand. It's not urgent.",
                "My name is Maria Lopez, phone is 555 000 1111, address is 12 Oak Street, Springfield.",
                "The first available window works for me.",
                "Yes, that's all, thanks.",
            ]
        )
        assert any("all set" in r.text.lower() for r in fake.replies.values()), fake.all_text()
        await _event(
            v,
            "call_ended",
            call_id,
            extra={"recording_url": "https://rec.test/a.wav", "call_cost": {"combined_cost": 12.5}},
        )
        await _event(v, "call_analyzed", call_id, extra={"call_analysis": {"user_sentiment": "Positive"}})
        handled = await pump(v, d, admin_engine, queue)
        assert "summarizer:call.completed" in handled and "notifier:call.summarized" in handled, handled

        # Dashboard API: the job and the call summary are there.
        api = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=v.world.app),  # type: ignore[arg-type]
            base_url="http://api",
            headers={"x-tenant-id": str(v.tid)},
        )
        jobs = (await api.get("/v1/jobs")).json()["items"]
        assert len(jobs) == 1 and jobs[0]["status"] in ("scheduled", "confirmed", "booked"), jobs
        call = (await v.rows(Call, Call.provider_call_id == call_id))[0]
        out = (await api.get(f"/v1/calls/{call.id}")).json()
        await api.aclose()
        assert out["summary"].startswith("Booked"), out
        assert "Maria Lopez" in out["summary"]

        # The owner got the summary; the customer got a confirmation from the tenant's number.
        summaries = [e for e in d.email.sent if "Booked" in e.subject]  # type: ignore[attr-defined]
        to = [e.to for e in summaries]
        assert "owner@acme.example" in to and len(to) == len(set(to)), to
        assert d.customer_sms.sent and d.customer_sms.sent[0].from_number == v.number  # type: ignore[attr-defined]
        assert "confirmed" in d.customer_sms.sent[0].body  # type: ignore[attr-defined]

        # Recording copied to our bucket; costs per component, total on the call.
        assert any(k.endswith(".wav") for k in d.blobs.blobs)  # type: ignore[attr-defined]
        costs = {c.component for c in await v.rows(UsageCost, UsageCost.call_id == call.id)}
        assert {"retell", "email", "sms"} <= costs, costs
        call = (await v.rows(Call, Call.provider_call_id == call_id))[0]
        assert call.cost_cents is not None and call.cost_cents >= 12, call.cost_cents

        # Redelivery changes nothing (processed_messages + notification dedupe keys).
        sent_before = len(d.email.sent)  # type: ignore[attr-defined]
        await _event(v, "call_ended", call_id)
        await pump(v, d, admin_engine, queue)
        assert len(d.email.sent) == sent_before  # type: ignore[attr-defined]

        # The visit is later today, so no reminder fits. Had it been booked two days ahead, 24 h and 2 h
        # reminders are scheduled; the sweep sends each once, from the tenant's number.
        assert not await v.rows(Notification, Notification.status == "scheduled")
        job_id = jobs[0]["id"]
        early = PostCallDeps(**{**d.__dict__, "clock": lambda: v.deps.now() - timedelta(days=2)})
        await notify_booking(early, v.tid, {"job_id": job_id})
        reminders = await v.rows(Notification, Notification.status == "scheduled")
        assert sorted(r.template for r in reminders) == ["reminder_24h", "reminder_2h"]
        due = min(r.due_at for r in reminders)
        at_due = PostCallDeps(**{**d.__dict__, "clock": lambda: due})
        texts = len(d.customer_sms.sent)  # type: ignore[attr-defined]
        assert await send_due_reminders(at_due) == 1
        assert await send_due_reminders(at_due) == 0
        assert len(d.customer_sms.sent) == texts + 1  # type: ignore[attr-defined]
        assert "tomorrow" in d.customer_sms.sent[-1].body  # type: ignore[attr-defined]
    finally:
        await d.http.aclose()
        await v.close()


async def test_dropped_emergency_transfer_alerts_once(settings, app_engine, admin_engine):
    v = await voice_world(settings, app_engine)
    d = postcall_deps(v, admin_engine)
    queue = MemoryQueue()
    try:
        call_id, decision = await v.ring()
        fake, sess = await v.connect(call_id, decision["metadata"])
        await sess.receive(fake.say("My car is trapped, the spring broke!"))
        await sess.drain()
        await sess.close()
        target = fake.reply(1).transfer_number
        await _event(v, "transfer_started", call_id, transfer=target)
        await _event(v, "transfer_cancelled", call_id, transfer=target)
        await _event(v, "call_ended", call_id)
        handled = await pump(v, d, admin_engine, queue)
        assert "notifier:transfer.failed" in handled and "notifier:callback.created" in handled, handled
        urgent_sms = [m for m in d.staff_sms.sent if "URGENT" in m.body.upper()]  # type: ignore[attr-defined]
        assert len({m.to for m in urgent_sms}) == len(urgent_sms) >= 1, urgent_sms
        urgent_mail = [e for e in d.email.sent if e.tag == "urgent"]  # type: ignore[attr-defined]
        assert len({e.to for e in urgent_mail}) == len(urgent_mail)
        rows = await v.rows(Notification, Notification.template == "urgent")
        assert all(r.status == "sent" for r in rows) and len(rows) == len(urgent_sms) + len(urgent_mail)
    finally:
        await d.http.aclose()
        await v.close()


async def test_emergency_alert_falls_back_to_email_without_staff_sms(settings, app_engine, admin_engine):
    """Staff SMS not set up yet (STAFF_SMS_PROVIDER=none): an emergency still reaches the owner by email."""
    v = await voice_world(settings, app_engine)
    d = postcall_deps(v, admin_engine)
    d.staff_sms = NoSms()
    queue = MemoryQueue()
    try:
        call_id, decision = await v.ring()
        fake, sess = await v.connect(call_id, decision["metadata"])
        await sess.receive(fake.say("My car is trapped, the spring broke!"))
        await sess.drain()
        await sess.close()
        target = fake.reply(1).transfer_number
        await _event(v, "transfer_started", call_id, transfer=target)
        await _event(v, "transfer_cancelled", call_id, transfer=target)
        await _event(v, "call_ended", call_id)
        await pump(v, d, admin_engine, queue)
        urgent_mail = [e for e in d.email.sent if e.tag == "urgent"]  # type: ignore[attr-defined]
        assert len(urgent_mail) >= 1 and len({e.to for e in urgent_mail}) == len(urgent_mail)
        sent = await v.rows(Notification, Notification.template == "urgent", Notification.channel == "email")
        assert sent and all(r.status == "sent" for r in sent)
    finally:
        await d.http.aclose()
        await v.close()


async def test_owner_summary_survives_no_model_and_unknown_tenant_events(settings, app_engine, admin_engine):
    """A message for a call we can't find is a no-op, not a crash loop."""
    v = await voice_world(settings, app_engine)
    d = postcall_deps(v, admin_engine)
    try:
        from app.workers.queue import Message

        m = Message(
            "1-0",
            "summarizer",
            {
                "event_id": str(uuid.uuid4()),
                "tenant_id": str(v.tid),
                "type": "call.completed",
                "payload": {"call_id": str(uuid.uuid4())},
            },
        )
        assert await once("summarizer", m, lambda: HANDLERS["summarizer"](d, m), d.engine)
        assert not await once("summarizer", m, lambda: HANDLERS["summarizer"](d, m), d.engine)
    finally:
        await d.http.aclose()
        await v.close()
