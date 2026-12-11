"""Every scripted conversation in every vertical pack, through the real graph with the fake LLM."""

from __future__ import annotations

import pytest

from app.core.config.packs import TestConversation

from .harness import given_existing_booking, make_world, pack_conversations

CONVERSATIONS = pack_conversations()


@pytest.mark.parametrize("conv", CONVERSATIONS, ids=[c.name for c in CONVERSATIONS])
async def test_pack_conversation(conv: TestConversation, settings, app_engine):
    world = await make_world(settings, app_engine, when=conv.when)
    try:
        if "existing_booking" in conv.given:
            await given_existing_booking(world, conv.caller_phone)
        res = await world.converse(conv.channel, conv.caller_phone, conv.turns)
    finally:
        await world.close()
    s = res.session
    exp = conv.expect
    transcript = "\n".join(res.said)
    debug = f"tools={s.tools_called()} level={s.triage_level} lang={s.lang}\n{transcript}"
    if exp.tool:
        assert s.succeeded(exp.tool), debug
    if exp.urgency:
        assert s.triage_level == exp.urgency, debug
    if exp.language:
        assert s.lang == exp.language, debug
    for bad in exp.forbidden:
        assert bad not in transcript, debug


def test_emergencies_are_in_the_suite():
    """Acceptance: emergency scenarios must transfer 100%; make sure the suite actually has them."""
    safety = [c for c in CONVERSATIONS if c.expect.urgency == "safety"]
    assert safety and all(c.expect.tool == "transfer_to_oncall" for c in safety)
