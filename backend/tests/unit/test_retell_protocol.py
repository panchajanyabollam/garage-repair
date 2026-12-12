"""Retell wire formats, signatures and provisioning bodies (no database)."""

from __future__ import annotations

import asyncio
import json

from app.channels.voice.retell import protocol as p
from app.channels.voice.retell.agent_provisioner import language_value
from app.channels.voice.retell.signature import sign, verify


def test_parse_every_inbound_type():
    assert isinstance(p.parse_ws('{"interaction_type":"ping_pong","timestamp":5}'), p.PingPongIn)
    cd = p.parse_ws({"interaction_type": "call_details", "call": {"call_id": "c1", "extra": 1}})
    assert isinstance(cd, p.CallDetails) and cd.call["call_id"] == "c1"
    rr = p.parse_ws(
        {
            "interaction_type": "response_required",
            "response_id": 3,
            "transcript": [
                {"role": "agent", "content": "hi", "words": []},
                {"role": "user", "content": "yo"},
            ],
            "new_field_from_retell": True,
        }
    )
    assert isinstance(rr, p.ResponseRequired) and rr.response_id == 3 and rr.transcript[1].content == "yo"
    assert isinstance(
        p.parse_ws({"interaction_type": "reminder_required", "response_id": 4}), p.ReminderRequired
    )
    assert isinstance(p.parse_ws({"interaction_type": "update_only", "transcript": []}), p.UpdateOnly)
    assert p.parse_ws({"interaction_type": "something_new"}) is None


def test_dump_omits_unset_fields():
    out = json.loads(p.dump(p.ResponseOut(response_id=2, content="Hi", content_complete=True)))
    assert out == {"response_type": "response", "response_id": 2, "content": "Hi", "content_complete": True}
    cfg = json.loads(p.dump(p.ConfigOut()))
    assert cfg == {
        "response_type": "config",
        "config": {"auto_reconnect": True, "call_details": True, "transcript_with_tool_calls": False},
    }
    t = json.loads(
        p.dump(p.ResponseOut(response_id=1, content_complete=True, transfer_number="+15550100001"))
    )
    assert t["transfer_number"] == "+15550100001" and "end_call" not in t


def test_signature_roundtrip_and_rejections():
    body = b'{"event":"call_ended"}'
    header = sign(body, "key_abc", now_ms=1_000_000)
    assert verify(body, "key_abc", header, now_ms=1_000_000 + 60_000)
    assert not verify(body + b" ", "key_abc", header, now_ms=1_000_000)  # tampered body
    assert not verify(body, "other_key", header, now_ms=1_000_000)
    assert not verify(body, "key_abc", header, now_ms=1_000_000 + 6 * 60_000)  # too old
    assert not verify(body, "key_abc", None)
    assert not verify(body, "key_abc", "garbage")
    assert not verify(body, "", header, now_ms=1_000_000)


def test_event_idempotency_keys():
    ended = p.CallEvent.model_validate({"event": "call_ended", "call": {"call_id": "c9"}})
    assert ended.idempotency_key() == "retell:call_ended:c9"
    t1 = p.CallEvent.model_validate(
        {
            "event": "transfer_started",
            "call": {"call_id": "c9", "start_timestamp": 7},
            "transfer_destination": {"number": "+15550100001"},
        }
    )
    t2 = t1.model_copy(update={"transfer_destination": {"number": "+15550100009"}})
    assert t1.idempotency_key() != t2.idempotency_key()


def test_inbound_webhook_shape():
    body = p.InboundWebhook.model_validate(
        {
            "event": "call_inbound",
            "event_timestamp": 1,
            "call_inbound": {"call_id": "c1", "from_number": "+1312", "to_number": "+1773", "agent_id": "a"},
        }
    )
    assert body.call_inbound.to_number == "+1773"
    out = p.InboundResponse(call_inbound=p.InboundDecision(override_agent_id="agent_x", metadata={"k": "v"}))
    assert out.model_dump(exclude_none=True) == {
        "call_inbound": {"override_agent_id": "agent_x", "metadata": {"k": "v"}}
    }


def test_language_value():
    assert language_value(["en", "es"]) == ("multi", ["en-US", "es-ES"])
    assert language_value(["es"]) == ("es", "es-ES")
    assert language_value([]) == ("en", "en-US")


def test_session_config_and_ping_without_a_database():
    from app.channels.voice.retell.llm_ws import RetellLLMSession

    sent: list[dict] = []

    async def send(raw: str) -> None:
        sent.append(json.loads(raw))

    async def run() -> None:
        s = RetellLLMSession(deps=None, call_id="c1", send=send)  # type: ignore[arg-type]
        await s.open()
        await s.receive('{"interaction_type":"ping_pong","timestamp":42}')
        await s.receive("{not json")
        await s.receive('{"interaction_type":"update_only","transcript":[]}')
        await s.drain()

    asyncio.run(run())
    assert sent[0]["response_type"] == "config" and sent[0]["config"]["auto_reconnect"] is True
    assert sent[1] == {"response_type": "ping_pong", "timestamp": 42}
    assert len(sent) == 2


def test_websocket_endpoint_speaks_the_protocol():
    """The FastAPI adapter: config first, pong echo, and a call we can't place gets a line + end_call."""
    from fastapi.testclient import TestClient

    from app.channels.voice.retell.llm_ws import VoiceDeps
    from app.core.config.effective import MemoryConfigCache
    from app.core.services.holds import MemoryHoldStore
    from app.integrations.fakes.retell import FakeRetellAPI
    from app.main_api import create_app
    from app.settings import Settings

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    app = create_app(
        settings, health_checks={}, config_cache=MemoryConfigCache(), hold_store=MemoryHoldStore()
    )
    app.state.voice = VoiceDeps(settings=settings, runtime=None, retell=FakeRetellAPI())  # type: ignore[arg-type]
    with TestClient(app).websocket_connect("/v1/voice/retell/llm/call_x") as ws:
        assert ws.receive_json()["response_type"] == "config"
        ws.send_text('{"interaction_type":"ping_pong","timestamp":7}')
        assert ws.receive_json() == {"response_type": "ping_pong", "timestamp": 7}
        ws.send_text('{"interaction_type":"call_details","call":{"call_id":"call_x"}}')
        out = ws.receive_json()
        assert out["response_id"] == 0 and out["end_call"] is True and out["content"]
