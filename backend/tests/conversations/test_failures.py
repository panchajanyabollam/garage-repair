"""BUILD_SPEC 18.3 failure scenarios: nobody on call, transfer fails, LLM timeout/outage, tool errors."""

from __future__ import annotations

from sqlalchemy import select

from app.agent.core_client import CoreClient, CoreError
from app.core.db.session import tenant_session
from app.core.models import Callback, Interaction, UsageCost
from app.integrations.fakes.llm import FailingLLM, ScriptedReceptionistLLM

from .harness import make_world

EMERGENCY = ["My garage door fell on my car and my kid is trapped inside, please help!"]


async def _callbacks(app_engine, tenant_id):
    async with tenant_session(tenant_id, app_engine) as db:
        return (await db.scalars(select(Callback))).all()


async def test_emergency_voice_transfers_with_ring_list(settings, app_engine):
    world = await make_world(settings, app_engine)
    try:
        res = await world.converse("voice", "+15550007001", EMERGENCY)
    finally:
        await world.close()
    assert res.session.triage_level == "safety"
    # Dave, the on-call tech, then Alice, the owner (transfer_policy.ring_sequence)
    assert res.transfers and res.transfers[0].numbers == ["+15550100001", "+15550100009"]
    assert res.session.ended and res.session.outcome == "transferred"
    assert "911" in res.text


async def test_nobody_on_call_falls_back_to_urgent_callback(settings, app_engine):
    world = await make_world(settings, app_engine, oncall=False)
    try:
        res = await world.converse("voice", "+15550007002", EMERGENCY)
    finally:
        await world.close()
    assert not res.transfers
    assert res.session.outcome == "urgent_callback"
    cbs = await _callbacks(app_engine, world.tenant_id)
    assert [c.urgency for c in cbs] == ["safety"]
    assert "call you back" in res.text


async def test_transfer_fails_then_urgent_callback(settings, app_engine):
    world = await make_world(settings, app_engine)
    try:
        res = await world.converse("voice", "+15550007003", EMERGENCY)
        assert res.transfers
        said = await world.runtime.transfer_failed(res.session.conversation_id)
    finally:
        await world.close()
    assert "call you back" in said
    cbs = await _callbacks(app_engine, world.tenant_id)
    assert len(cbs) == 1 and cbs[0].urgency == "safety" and "transfer failed" in cbs[0].reason


async def test_text_channel_emergency_pages_oncall(settings, app_engine):
    world = await make_world(settings, app_engine)
    try:
        res = await world.converse("sms", "+15550007004", EMERGENCY)
    finally:
        await world.close()
    assert res.session.outcome == "transferred" and not res.transfers
    assert len(await _callbacks(app_engine, world.tenant_id)) == 1


async def test_llm_first_token_timeout_falls_back(settings, app_engine):
    world = await make_world(
        settings,
        app_engine,
        llm=FailingLLM("stall"),
        fallback=ScriptedReceptionistLLM(model="fallback-model"),
        first_token_timeout_s=0.05,
    )
    try:
        res = await world.converse("chat", "+15550007005", ["Do you offer a warranty?", "That's all, thanks"])
    finally:
        await world.close()
    assert res.session.succeeded("answer_faq") and res.session.succeeded("end_call")
    assert all(u["fallback_used"] and u["model"] == "fallback-model" for u in res.session.usage)


async def test_both_models_down_says_fixed_line_and_records_callback(settings, app_engine):
    world = await make_world(settings, app_engine, llm=FailingLLM("error"), fallback=FailingLLM("error"))
    try:
        res = await world.converse("voice", "+15550007006", ["Hi, my opener is making noise."])
    finally:
        await world.close()
    assert res.session.ended and res.session.outcome == "llm_unavailable"
    assert "trouble on my end" in res.text
    assert len(await _callbacks(app_engine, world.tenant_id)) == 1


class FlakyBookingCore(CoreClient):
    """The first create_booking fails as if someone else took the slot."""

    failed = False

    async def post(self, path, body, idem=None):
        if path == "/create_booking" and not FlakyBookingCore.failed:
            FlakyBookingCore.failed = True
            raise CoreError(409, "slot_taken", "that window was just taken")
        return await super().post(path, body, idem)


async def test_tool_error_recovery_books_another_window(settings, app_engine):
    FlakyBookingCore.failed = False

    def wrap(c: CoreClient) -> CoreClient:
        c.__class__ = FlakyBookingCore
        return c

    world = await make_world(settings, app_engine, wrap_core=wrap)
    try:
        res = await world.converse(
            "chat",
            "+15550007007",
            [
                "My opener stopped working, not urgent.",
                "Kim Lee, 9 Oak Street, Springfield.",
                "The first one works.",
            ],
        )
    finally:
        await world.close()
    booking_attempts = [a for a in res.session.actions if a["tool"] == "create_booking"]
    assert [a["ok"] for a in booking_attempts] == [False, True], res.text
    assert res.session.outcome == "booked"


async def test_transcript_usage_and_outcome_are_recorded(settings, app_engine):
    world = await make_world(settings, app_engine)
    try:
        res = await world.converse("chat", "+15550007008", ["Do you offer a warranty?", "That's all, thanks"])
    finally:
        await world.close()
    async with tenant_session(world.tenant_id, app_engine) as db:
        items = (await db.scalars(select(Interaction).order_by(Interaction.occurred_at))).all()
        usage = (await db.scalars(select(UsageCost))).all()
    roles = [i.content.get("role") or i.content["type"] for i in items]
    assert roles[0] == "agent" and "caller" in roles and roles[-1] == "outcome"
    assert items[-1].content["outcome"] == "ended"
    assert len(usage) == len(res.session.usage) and all(u.component == "llm" for u in usage)
