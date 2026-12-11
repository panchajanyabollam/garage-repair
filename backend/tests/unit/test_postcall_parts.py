"""Phase 5 pieces that need no database: summaries, SMS segments, templates, email/SMS adapters."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app.agent.llm.types import Completion, FirstToken, LLMEvent, Msg, ToolSpec, Usage
from app.agent.summary import headline, summarize
from app.integrations.fakes.messaging import FakeSms
from app.integrations.fakes.retell import FakeRetellAPI
from app.integrations.messaging.base import Email, MessagingError, NotConfigured, Sms, segments
from app.integrations.messaging.email_senders import PostmarkEmail
from app.integrations.messaging.sms_senders import NoSms, RetellSms
from app.workers import messages as tpl
from app.workers.idempotency import message_key
from app.workers.queue import Message

BRIEF: dict[str, Any] = {
    "call_id": "c1",
    "company": "Acme Garage Doors",
    "lang": "en",
    "caller_name": "Maria Lopez",
    "caller_phone": "+15550001111",
    "triage_level": "routine",
    "outcome": "booked",
    "started_at": "Mon Dec 14, 9:05 AM",
    "duration_s": 95,
    "flags": {},
    "turns": [{"role": "user", "text": "My opener is broken"}, {"role": "agent", "text": "Booked."}],
    "jobs": [
        {
            "job_type_label": "Opener repair",
            "window": "Mon Dec 14, 8-10 AM",
            "address": "12 Oak St, Springfield",
        }
    ],
    "callbacks": [],
    "transfers": [],
    "summary": None,
}


class _LLM:
    name = "fake"
    model = "fake-summary"

    def __init__(self, text: str, fail: bool = False) -> None:
        self.text, self.fail, self.calls = text, fail, 0

    async def stream(
        self, *, system: str, messages: list[Msg], tools: list[ToolSpec], max_tokens: int
    ) -> AsyncIterator[LLMEvent]:
        self.calls += 1
        if self.fail:
            raise RuntimeError("boom")
        yield FirstToken()
        yield Completion(self.text, [], "end_turn", Usage("fake", self.model, 300, 40))


async def test_summary_without_model_is_factual():
    s = await summarize(BRIEF, None)
    assert s.headline == "Booked: Maria Lopez"
    assert "Opener repair, Mon Dec 14, 8-10 AM at 12 Oak St, Springfield." in s.text
    assert s.narrative == "" and not s.usage


async def test_summary_narrative_from_model_keeps_code_facts():
    llm = _LLM('Sure: {"narrative": "Caller is polite; gate code 1234.", "sentiment": "Positive"}')
    s = await summarize(BRIEF, llm)
    assert s.narrative == "Caller is polite; gate code 1234." and s.sentiment == "positive"
    assert s.text.startswith("Booked: Maria Lopez.") and "8-10 AM" in s.text
    assert s.usage[0].input_tokens == 300


@pytest.mark.parametrize("text", ["not json", '{"narrative": 5, "sentiment": "angry"}', "[1]"])
async def test_summary_tolerates_bad_model_output(text):
    s = await summarize(BRIEF, _LLM(text))
    assert "Opener repair" in s.text and s.sentiment is None


async def test_summary_survives_model_failure():
    s = await summarize(BRIEF, _LLM("", fail=True))
    assert s.narrative == "" and "Maria Lopez" in s.text


def test_headline_flags_emergencies_in_spanish():
    brief = {
        **BRIEF,
        "lang": "es",
        "outcome": "transfer_failed",
        "triage_level": "safety",
        "caller_name": None,
    }
    assert headline(brief) == "URGENTE: la transferencia no conectó (EMERGENCIA): +15550001111"


def test_sms_segments():
    assert segments("a" * 160) == 1
    assert segments("a" * 161) == 2
    assert segments("ñ" * 70) == 1
    assert segments("ñ" * 71) == 2


def test_templates():
    email = tpl.summary_email({**BRIEF, "summary": "x"}, "Booked: Maria.", "owner@example.com", "https://app")
    assert email.to == "owner@example.com" and "https://app/app/calls/c1" in email.text
    assert "Maria" in email.subject
    assert len(tpl.summary_sms(BRIEF, "y" * 1000)) <= 320
    assert "STOP" in tpl.booking_confirmation("en", "Acme", "opener repair", "Mon 8-10 AM", None)
    assert "STOP" in tpl.booking_confirmation("es", "Acme", "reparación", "lun 8-10", "12 Oak St")
    assert "+15550001111" in tpl.urgent_text("en", "Acme", "Maria", "+15550001111", "spring snapped")
    assert "tomorrow" in tpl.booking_reminder("en", "Acme", "opener repair", "Mon 8-10 AM", 24)


def test_message_key_prefers_outbox_event_id():
    assert message_key(Message(id="1-0", queue="q", body={"event_id": "e1"})) == "e1"
    assert message_key(Message(id="1-0", queue="q", body={})) == "1-0"


async def test_postmark_sends_and_maps_errors():
    seen: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen.append({"token": req.headers["x-postmark-server-token"], **body})
        if body["To"] == "bad@example.com":
            return httpx.Response(422, json={"ErrorCode": 300, "Message": "Invalid email"})
        return httpx.Response(200, json={"ErrorCode": 0, "MessageID": "pm-1"})

    pm = PostmarkEmail("tok", "DoorDesk <hi@doordesk.test>", transport=httpx.MockTransport(handler))
    ref = await pm.send(Email(to="o@example.com", subject="S", text="T", tag="call_summary"))
    assert ref == "pm-1"
    assert seen[0]["token"] == "tok" and seen[0]["Tag"] == "call_summary"
    assert seen[0]["MessageStream"] == "outbound"
    with pytest.raises(MessagingError, match="Invalid email"):
        await pm.send(Email(to="bad@example.com", subject="S", text="T"))


async def test_retell_sms_uses_dynamic_message():
    api = FakeRetellAPI()
    sms = RetellSms(api, agent_id="agent_sms")
    with pytest.raises(NotConfigured):
        await sms.send(Sms(to="+15550001111", body="hi"))
    await sms.send(Sms(to="+15550001111", body="hi", from_number="+13125550000"))
    sent = api.sms[-1]
    assert sent["retell_llm_dynamic_variables"] == {"message": "hi"}
    assert sent["override_agent_id"] == "agent_sms" and sent["from_number"] == "+13125550000"


async def test_disabled_and_fake_sms():
    with pytest.raises(NotConfigured):
        await NoSms().send(Sms(to="+1", body="x"))
    fake = FakeSms(require_from=True)
    with pytest.raises(NotConfigured):
        await fake.send(Sms(to="+1", body="x"))
