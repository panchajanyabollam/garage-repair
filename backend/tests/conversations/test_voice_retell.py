"""Phase 4 acceptance: the Retell voice channel driven by FakeRetell (BUILD_SPEC 9.7, 20 phase 4).

Each test provisions a fresh tenant through the provisioner (fake Retell API), rings its number through the
signed `call_inbound` webhook, then plays Retell's side of the Custom LLM WebSocket with `FakeRetellCall`
against `RetellLLMSession`, with the real agent graph, core API and Postgres (RLS on).
"""

from __future__ import annotations

import asyncio
import json
import statistics
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import SecretStr
from sqlalchemy import func, select

from app.agent.runtime import AgentEvent
from app.channels.voice.retell.agent_provisioner import provision_tenant
from app.channels.voice.retell.llm_ws import RetellLLMSession, VoiceDeps
from app.channels.voice.retell.reconcile import reconcile
from app.channels.voice.retell.signature import sign
from app.core.db.session import tenant_session
from app.core.models import Call, Callback, OutboxEvent, PhoneVerification, RetellAgent, Tenant, Transfer
from app.integrations.fakes.retell import FakeRetellAPI, FakeRetellCall

from .harness import World, clock_for, make_world

CALLER = "+15550001111"
LATENCIES_MS: list[float] = []


@dataclass
class Voice:
    world: World
    deps: VoiceDeps
    api: FakeRetellAPI
    number: str
    http: httpx.AsyncClient

    @property
    def tid(self) -> uuid.UUID:
        return self.world.tenant_id

    async def post_signed(self, path: str, body: dict[str, Any], *, key: str | None = None) -> httpx.Response:
        raw = json.dumps(body).encode()
        secret = key or self.deps.settings.RETELL_API_KEY.get_secret_value()  # type: ignore[union-attr]
        return await self.http.post(path, content=raw, headers={"x-retell-signature": sign(raw, secret)})

    async def ring(self, caller: str = CALLER) -> tuple[str, dict[str, Any]]:
        call_id = f"call_{uuid.uuid4().hex}"
        r = await self.post_signed(
            "/v1/voice/retell/inbound",
            {
                "event": "call_inbound",
                "call_inbound": {"call_id": call_id, "from_number": caller, "to_number": self.number},
            },
        )
        assert r.status_code == 200, r.text
        return call_id, r.json()["call_inbound"]

    async def connect(self, call_id: str, metadata: dict[str, Any], caller: str = CALLER):
        fake = FakeRetellCall(call_id=call_id, from_number=caller, to_number=self.number, metadata=metadata)
        sess = RetellLLMSession(self.deps, call_id, fake.on_server_frame)
        await sess.open()
        await sess.receive(fake.call_details())
        await sess.drain()
        return fake, sess

    async def call(self, turns: list[str], caller: str = CALLER):
        call_id, decision = await self.ring(caller)
        fake, sess = await self.connect(call_id, decision["metadata"], caller)
        for text in turns:
            if sess.ended:
                break
            await sess.receive(fake.say(text))
            await sess.drain()
        await sess.close()
        LATENCIES_MS.extend(sess.latencies_ms)
        return call_id, fake, sess

    async def rows(self, model: Any, *where: Any) -> list[Any]:
        async with tenant_session(self.tid, self.deps.engine) as db:
            return list((await db.scalars(select(model).where(*where))).all())

    async def close(self) -> None:
        await self.http.aclose()
        await self.world.close()


async def voice_world(settings, app_engine, **kw: Any) -> Voice:
    world = await make_world(settings, app_engine, **kw)
    now = clock_for(kw.get("when", "in_hours"))
    api = FakeRetellAPI()
    settings = settings.model_copy(update={"RETELL_API_KEY": SecretStr("key_test_webhooks")})
    deps = VoiceDeps(
        settings=settings, runtime=world.runtime, retell=api, engine=app_engine, clock=lambda: now
    )
    world.app.state.voice = deps  # type: ignore[attr-defined]
    res = await provision_tenant(deps, world.tenant_id, area_codes=[312])
    http = httpx.AsyncClient(transport=httpx.ASGITransport(app=world.app), base_url="http://api")  # type: ignore[arg-type]
    return Voice(world, deps, api, res.numbers[0], http)


# --- provisioning --------------------------------------------------------------------------------


async def test_provisioner_creates_agents_and_binds_number(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        agents = {a.language: a for a in await v.rows(RetellAgent)}
        assert set(agents) == {"multi", "fallback"}
        voice = v.api.agents[agents["multi"].retell_agent_id]
        assert voice["response_engine"] == {
            "type": "custom-llm",
            "llm_websocket_url": settings.RETELL_LLM_WS_URL,
        }
        assert voice["language"] == ["en-US", "es-ES"] and "transfer_ended" in voice["webhook_events"]
        fb = v.api.agents[agents["fallback"].retell_agent_id]
        assert fb["response_engine"]["type"] == "retell-llm"
        llm = v.api.llms[agents["fallback"].retell_llm_id]
        assert "take a message" in llm["general_prompt"] and llm["start_speaker"] == "agent"
        num = v.api.numbers[v.number]
        assert num["area_code"] == 312
        assert num["inbound_agents"] == [{"agent_id": fb["agent_id"], "weight": 1}]
        assert num["inbound_webhook_url"] == settings.RETELL_INBOUND_URL
        # again: nothing new is bought or created; unchanged config -> no agent updates
        again = await provision_tenant(v.deps, v.tid)
        assert again.numbers == [v.number] and again.actions == ["numbers_rebound"]
        assert len(v.api.numbers) == 1 and len(v.api.agents) == 2
    finally:
        await v.close()


async def test_provisioner_falls_back_to_other_area_codes(settings, app_engine):
    world = await make_world(settings, app_engine)
    api = FakeRetellAPI(unavailable_area_codes={312, 773})
    deps = VoiceDeps(settings=settings, runtime=world.runtime, retell=api, engine=app_engine)
    try:
        res = await provision_tenant(deps, world.tenant_id, area_codes=[312, 773, 872])
        assert api.numbers[res.numbers[0]]["area_code"] == 872
    finally:
        await world.close()


# --- inbound webhook -----------------------------------------------------------------------------


async def test_inbound_switches_to_voice_agent_and_dedupes_retries(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        call_id = f"call_{uuid.uuid4().hex}"
        body = {
            "event": "call_inbound",
            "call_inbound": {"call_id": call_id, "from_number": CALLER, "to_number": v.number},
        }
        first = (await v.post_signed("/v1/voice/retell/inbound", body)).json()["call_inbound"]
        retry = (await v.post_signed("/v1/voice/retell/inbound", body)).json()["call_inbound"]
        agents = {a.language: a.retell_agent_id for a in await v.rows(RetellAgent)}
        assert first["override_agent_id"] == agents["multi"]
        assert first["metadata"]["tenant_id"] == str(v.tid)
        assert first["dynamic_variables"]["company_name"]
        assert retry["metadata"]["conversation_id"] == first["metadata"]["conversation_id"]
        assert len(await v.rows(Call, Call.provider_call_id == call_id)) == 1
        bad = await v.post_signed("/v1/voice/retell/inbound", body, key="wrong-key")
        assert bad.status_code == 401
        unknown = {**body, "call_inbound": {**body["call_inbound"], "to_number": "+19995550000"}}
        r = await v.post_signed("/v1/voice/retell/inbound", unknown)
        assert r.status_code == 200 and r.json()["call_inbound"].get("override_agent_id") in (
            None,
            settings.RETELL_PLATFORM_VOICEMAIL_AGENT_ID,
        )
    finally:
        await v.close()


async def test_paused_tenant_gets_the_fallback_agent(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        async with tenant_session(v.tid, app_engine) as db:
            (await db.get(Tenant, v.tid)).status = "paused"  # type: ignore[union-attr]
        _, decision = await v.ring()
        fb = next(a for a in await v.rows(RetellAgent) if a.language == "fallback")
        assert decision["override_agent_id"] == fb.retell_agent_id
        assert decision["metadata"]["mode"] == "fallback"
    finally:
        await v.close()


# --- the WebSocket conversation ------------------------------------------------------------------


async def test_greeting_and_booking_over_websocket(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        call_id, fake, _ = await v.call(
            [
                "Hi, my garage door opener stopped working, the door won't move with the remote but I can open it "
                "by hand. It's not urgent.",
                "My name is Maria Lopez, phone is 555 000 1111, address is 12 Oak Street, Springfield.",
                "The first available window works for me.",
                "Yes, that's all, thanks.",
            ]
        )
        assert fake.frames[0]["response_type"] == "config"
        assert "Acme" in fake.greeting  # response 0, before the caller says anything
        assert any("all set" in r.text.lower() for r in fake.replies.values()), fake.all_text()
        assert all(r.complete for r in fake.replies.values())
        call = (await v.rows(Call, Call.provider_call_id == call_id))[0]
        s = await v.world.runtime.store.load(str(call.conversation_id))
        assert s is not None and s.succeeded("create_booking"), fake.all_text()
        assert fake.replies[max(fake.replies)].end_call, "the call ends after the goodbye"
        call = (await v.rows(Call, Call.provider_call_id == call_id))[0]
        assert call.latency_p50_ms is not None and call.outcome == "booked"
    finally:
        await v.close()


async def test_spanish_call(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        _, fake, sess = await v.call(
            [
                "Hola, el motor de mi puerta de garaje hace mucho ruido, no es urgente.",
                "Soy Ana Torres, mi número es 555 000 1112, vivo en 20 Maple Street, Springfield.",
                "El primer horario disponible está bien.",
            ],
            caller="+15550001112",
        )
        assert sess.lang == "es"
        last = fake.replies[max(fake.replies)].text.lower()
        assert any(w in last for w in ("cita", "agend", "reserv", "confirm")), fake.all_text()
    finally:
        await v.close()


async def test_emergency_transfers_to_oncall(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        call_id, fake, _ = await v.call(
            ["My garage door spring snapped and my car is trapped inside, I need to get to work!"]
        )
        rep = fake.reply(1)
        assert rep.transfer_number == "+15550100001", fake.frames  # Acme's on-call tech
        assert "connecting you" in rep.text.lower() and rep.complete
        transfers = await v.rows(Transfer)
        assert [t.status for t in transfers] == ["requested"]
        # Retell reports the bridge; the call then ends as transferred.
        await _event(v, "transfer_started", call_id, transfer="+15550100001")
        await _event(v, "transfer_bridged", call_id, transfer="+15550100001")
        await _event(v, "call_ended", call_id)
        call = (await v.rows(Call, Call.provider_call_id == call_id))[0]
        assert call.outcome == "transferred" and call.ended_at is not None
        assert not await v.rows(OutboxEvent, OutboxEvent.type == "transfer.failed")
    finally:
        await v.close()


async def test_transfer_failure_tries_next_then_takes_urgent_callback(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        call_id, decision = await v.ring()
        fake, sess = await v.connect(call_id, decision["metadata"])
        await sess.receive(fake.say("The spring broke and my car is trapped in the garage!"))
        await sess.drain()
        numbers = sess.transfer["numbers"]  # type: ignore[index]
        assert fake.reply(1).transfer_number == numbers[0]
        for i in range(1, len(numbers)):  # each target doesn't answer; Retell hands the caller back
            await sess.receive(fake.say(""))
            await sess.drain()
            assert fake.reply(1 + i).transfer_number == numbers[i]
        await sess.receive(fake.say(""))
        await sess.drain()
        final = fake.reply(len(numbers) + 1)
        assert final.end_call and "call you back" in final.text.lower(), fake.all_text()
        await sess.close()
        cbs = await v.rows(Callback, Callback.urgency.in_(("safety", "urgent")))
        assert len(cbs) == 1
        # The ended webhook must not take a second callback for the same emergency.
        await _event(v, "call_ended", call_id)
        assert len(await v.rows(Callback, Callback.urgency.in_(("safety", "urgent")))) == 1
        call = (await v.rows(Call, Call.provider_call_id == call_id))[0]
        assert call.outcome == "transfer_failed"
    finally:
        await v.close()


async def test_browser_call_emergency_takes_urgent_callback_instead_of_transfer(settings, app_engine):
    """Retell can't transfer web calls: say so, take the urgent callback, end the call cleanly."""
    v = await voice_world(settings, app_engine)
    try:
        call_id, decision = await v.ring()
        fake, sess = await v.connect(call_id, {**decision["metadata"], "web_call": True})
        await sess.receive(fake.say("The spring broke and my car is trapped in the garage!"))
        await sess.drain()
        final = fake.reply(1)
        assert final.transfer_number is None and final.end_call, fake.frames
        assert "test call from the browser" in final.text and "call you back" in final.text.lower()
        await sess.close()
        assert len(await v.rows(Callback, Callback.urgency.in_(("safety", "urgent")))) == 1
        assert not await v.rows(Transfer)
    finally:
        await v.close()


async def test_dropped_transfer_still_alerts_owner(settings, app_engine):
    """Transfer sent, caller never comes back (cold transfer unanswered): the end webhook raises the alarm."""
    v = await voice_world(settings, app_engine)
    try:
        call_id, decision = await v.ring()
        fake, sess = await v.connect(call_id, decision["metadata"])
        await sess.receive(fake.say("My car is trapped, the spring broke!"))
        await sess.drain()
        await sess.close()
        await _event(v, "transfer_started", call_id, transfer=fake.reply(1).transfer_number)
        await _event(v, "transfer_cancelled", call_id, transfer=fake.reply(1).transfer_number)
        await _event(v, "call_ended", call_id)
        assert len(await v.rows(Callback, Callback.urgency.in_(("safety", "urgent")))) == 1
        assert len(await v.rows(OutboxEvent, OutboxEvent.type == "transfer.failed")) == 1
        assert [t.status for t in await v.rows(Transfer)] == ["no_answer"]
    finally:
        await v.close()


async def test_end_call_for_spam(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        _, fake, sess = await v.call(["Hello, I'm calling about your car's extended warranty."])
        assert fake.reply(1).end_call and sess.ended
    finally:
        await v.close()


async def test_stale_response_ids_are_dropped(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        call_id, decision = await v.ring()
        fake, sess = await v.connect(call_id, decision["metadata"])
        # 1) superseded before it started: never answered
        await sess.receive(fake.say("Hi, my opener is"))
        await sess.receive(fake.say("broken, it's not urgent."))  # Retell: the caller kept talking
        await sess.drain()
        assert 1 not in fake.replies and fake.reply(2).complete
        # 2) superseded mid-stream: the rest of reply 3 is dropped, reply 4 is answered
        slow = _Slow(v.deps.runtime)
        v.deps.runtime.turn = slow.turn  # type: ignore[method-assign]
        await sess.receive(fake.say("Maria Lopez, 12 Oak Street, Springfield."))
        await slow.first_chunk.wait()
        await sess.receive(fake.say("Sorry, phone is 555 000 1111."))
        await sess.drain()
        r3 = [f for f in fake.frames if f.get("response_id") == 3]
        assert r3 and not any(f.get("content_complete") for f in r3), "stale reply must not complete"
        assert fake.reply(4).complete
    finally:
        await v.close()


async def test_reconnect_resumes_without_regreeting(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        call_id, decision = await v.ring()
        fake, sess = await v.connect(call_id, decision["metadata"])
        await sess.receive(fake.say("Hi, my garage door opener stopped working, not urgent."))
        await sess.drain()
        await sess.close()  # socket dropped
        frames_before = len(fake.frames)
        sess2 = RetellLLMSession(v.deps, call_id, fake.on_server_frame)  # Retell reconnects
        await sess2.open()
        await sess2.receive(fake.call_details())
        await sess2.drain()
        assert sess2.resumed
        assert not [f for f in fake.frames[frames_before:] if f.get("response_id") == 0], "no second greeting"
        await sess2.receive(
            fake.say("My name is Maria Lopez, phone is 555 000 1111, address is 12 Oak Street, Springfield.")
        )
        await sess2.drain()
        s = await v.world.runtime.store.load(sess2.conversation_id or "")
        assert s is not None and len([m for m in s.messages if m.role == "user"]) >= 2
    finally:
        await v.close()


async def test_unregistered_call_is_refused(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        fake, sess = await v.connect(f"call_{uuid.uuid4().hex}", {"tenant_id": str(v.tid)})
        assert fake.reply(0).end_call and sess.ended
    finally:
        await v.close()


async def test_reminder_says_still_there(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        call_id, decision = await v.ring()
        fake, sess = await v.connect(call_id, decision["metadata"])
        await sess.receive(fake.say("", reminder=True))
        await sess.drain()
        assert "still there" in fake.reply(1).text.lower()
    finally:
        await v.close()


# --- events webhook, web call, reconciliation ----------------------------------------------------


async def test_call_ended_is_stored_once(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        call_id, _ = await v.ring()
        for _ in range(2):  # Retell retries
            assert (await _event(v, "call_ended", call_id)).status_code == 204
        call = (await v.rows(Call, Call.provider_call_id == call_id))[0]
        assert call.ended_at is not None and call.duration_s == 95 and call.transcript
        n = await _count(
            v, OutboxEvent.type == "call.completed", OutboxEvent.payload["call_id"].astext == str(call.id)
        )
        assert n == 1
        r = await v.http.post(
            "/v1/voice/retell/events", content=b"{}", headers={"x-retell-signature": "v=1,d=00"}
        )
        assert r.status_code == 401
    finally:
        await v.close()


async def test_web_call_endpoint(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        r = await v.http.post("/v1/voice/web-call", headers={"x-tenant-id": str(v.tid)})
        assert r.status_code == 201, r.text
        out = r.json()
        assert out["access_token"].startswith("fake-access-")
        assert out["transport"] == "gateway" and out["ice_servers"] == []
        rows = await v.rows(Call, Call.provider_call_id == out["call_id"])
        assert rows and rows[0].flags.get("web_call") and rows[0].conversation_id
        fake, sess = await v.connect(out["call_id"], {"tenant_id": str(v.tid)})
        assert "Acme" in fake.greeting and not sess.ended
    finally:
        await v.close()


async def test_reconciliation_recovers_calls_taken_by_fallback_agent(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        now_ms = int(v.deps.now().timestamp() * 1000)
        missed = v.api.add_call(
            from_number="+15550009999",
            to_number=v.number,
            start_timestamp=now_ms - 600_000,
            end_timestamp=now_ms - 540_000,
            duration_ms=60_000,
            transcript_object=[
                {"role": "agent", "content": "Thanks for calling, this is the message line."},
                {"role": "user", "content": "Hi, it's Joe, my door is stuck open, call me back."},
            ],
        )
        res = await reconcile(v.deps, now_ms - 3_600_000, now_ms)
        assert missed["call_id"] in res.reconciled
        call = (await v.rows(Call, Call.provider_call_id == missed["call_id"]))[0]
        assert call.flags["reconciled"] and call.ended_at is not None and call.conversation_id
        assert (
            await _count(
                v, OutboxEvent.type == "call.completed", OutboxEvent.payload["call_id"].astext == str(call.id)
            )
            == 1
        )
        again = await reconcile(v.deps, now_ms - 3_600_000, now_ms)
        assert missed["call_id"] not in again.reconciled
    finally:
        await v.close()


def test_turn_latency_p50_recorded():
    """Acceptance: turn latency p50 recorded (fake LLM, in-process core; the real number comes from staging)."""
    if LATENCIES_MS:
        p50 = statistics.median(LATENCIES_MS)
        print(f"\nvoice turn latency over {len(LATENCIES_MS)} turns: p50={p50:.0f} ms")
        assert p50 < 2000


# --- helpers -------------------------------------------------------------------------------------


async def _event(
    v: Voice, event: str, call_id: str, *, transfer: str | None = None, extra: dict[str, Any] | None = None
) -> httpx.Response:
    start = int(v.deps.now().timestamp() * 1000)
    body: dict[str, Any] = {
        "event": event,
        "call": {
            "call_id": call_id,
            "call_type": "phone_call",
            "direction": "inbound",
            "from_number": CALLER,
            "to_number": v.number,
            "metadata": {"tenant_id": str(v.tid)},
            "start_timestamp": start,
            "end_timestamp": start + 95_000,
            "disconnection_reason": "user_hangup",
            "transcript_object": [{"role": "agent", "content": "Hi"}, {"role": "user", "content": "Hello"}],
        },
    }
    if transfer:
        body["transfer_destination"] = {"number": transfer}
    body["call"].update(extra or {})
    return await v.post_signed("/v1/voice/retell/events", body)


async def _count(v: Voice, *where: Any) -> int:
    async with tenant_session(v.tid, v.deps.engine) as db:
        return int(await db.scalar(select(func.count()).select_from(OutboxEvent).where(*where)) or 0)


class _Slow:
    """Wraps runtime.turn so chunks trickle out like a real model streaming."""

    def __init__(self, runtime: Any) -> None:
        self._turn = runtime.turn
        self.first_chunk = asyncio.Event()

    async def turn(self, conversation_id: str, text: str) -> AsyncIterator[AgentEvent]:
        async for ev in self._turn(conversation_id, text):
            self.first_chunk.set()
            yield ev
            await asyncio.sleep(0.05)


async def test_phone_verification_call_reads_code_and_unlocks_transfers(settings, app_engine):
    """Owner adds a cell: we call it, read a code, the owner types it in; only then it gets transfers."""
    v = await voice_world(settings, app_engine, oncall=False)  # nobody verified yet
    h = {"x-tenant-id": str(v.tid)}
    try:
        assert (
            await v.http.post("/v1/voice/verify-phone", json={"phone": "+91 98765 43210"}, headers=h)
        ).status_code == 422
        r = await v.http.post("/v1/voice/verify-phone", json={"phone": "(312) 555-0142"}, headers=h)
        assert r.status_code == 201, r.text
        vid = r.json()["id"]
        placed = v.api.outbound_calls[-1]
        assert placed["to_number"] == "+13125550142" and placed["from_number"] == v.number
        code = placed["metadata"]["code"]
        assert len(code) == 6 and code.isdigit()
        assert not (await v.rows(PhoneVerification))[0].code_hash.endswith(code)  # only a hash is stored

        # Retell connects the call to our LLM socket: the code is read out twice, then it hangs up.
        fake = FakeRetellCall(
            call_id=placed["call_id"],
            from_number=v.number,
            to_number="+13125550142",
            metadata=placed["metadata"],
        )
        sess = RetellLLMSession(v.deps, placed["call_id"], fake.on_server_frame)
        await sess.open()
        await sess.receive(fake.call_details())
        await sess.drain()
        spoken = ", ".join(code)
        assert fake.greeting.count(spoken) == 2 and sess.ended, fake.frames
        await sess.close()
        # A forged code in the metadata is not read.
        forged = FakeRetellCall(
            call_id="call_x",
            from_number=v.number,
            to_number="+13125550142",
            metadata={**placed["metadata"], "code": "000000" if code != "000000" else "111111"},
        )
        s2 = RetellLLMSession(v.deps, "call_x", forged.on_server_frame)
        await s2.open()
        await s2.receive(forged.call_details())
        await s2.drain()
        assert "verification code" not in forged.greeting and s2.ended
        # Its lifecycle webhooks don't create a customer call.
        assert (
            await _event(v, "call_ended", placed["call_id"], extra={"metadata": placed["metadata"]})
        ).status_code == 204
        assert not await v.rows(Call, Call.provider_call_id == placed["call_id"])

        wrong = "123456" if code != "123456" else "654321"
        bad = await v.http.post(f"/v1/phone-verifications/{vid}/confirm", json={"code": wrong}, headers=h)
        assert bad.status_code == 422 and "4 tries left" in bad.text
        ok = await v.http.post(f"/v1/phone-verifications/{vid}/confirm", json={"code": code}, headers=h)
        assert ok.status_code == 200 and ok.json()["status"] == "verified"
        assert "+13125550142" in (await v.http.get("/v1/phone-verifications/verified", headers=h)).json()

        for _ in range(2):  # 3 calls per number per hour
            await v.http.post("/v1/voice/verify-phone", json={"phone": "3125550142"}, headers=h)
        limited = await v.http.post("/v1/voice/verify-phone", json={"phone": "3125550142"}, headers=h)
        assert limited.status_code == 429
    finally:
        await v.close()


async def test_caller_hanging_up_mid_booking_leaves_a_callback(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        call_id, fake, _ = await v.call(["My garage door spring broke and the door won't close."])
        assert (await _event(v, "call_ended", call_id)).status_code == 204
        cbs = await v.rows(Callback)
        assert len(cbs) == 1 and "hung up" in cbs[0].reason, fake.all_text()
        call = (await v.rows(Call, Call.provider_call_id == call_id))[0]
        assert call.outcome == "callback"
        # Retell retries the webhook: still one callback.
        await _event(v, "call_ended", call_id)
        assert len(await v.rows(Callback)) == 1
    finally:
        await v.close()


async def test_question_then_hang_up_is_abandoned_without_callback(settings, app_engine):
    v = await voice_world(settings, app_engine)
    try:
        call_id, _, _ = await v.call(["Hi, what brands do you service?"])
        await _event(v, "call_ended", call_id)
        assert not await v.rows(Callback)
        call = (await v.rows(Call, Call.provider_call_id == call_id))[0]
        assert call.outcome in ("abandoned", "info")
    finally:
        await v.close()
