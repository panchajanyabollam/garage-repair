"""Retell Custom LLM adapter tests.

Tests drive RetellSession.handle_event() directly with scripted fake LLM responses,
so no WebSocket transport or real model is needed.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from fake_llm import FakeLLM, call, last_tool_result, say
from receptionist.config import Settings
from receptionist.voice.retell_server import RetellSession

SETTINGS = Settings(llm_model="fake", llm_extra_body={})

# Simulated call_details event: to_number="" triggers default-tenant fallback
CALL_DETAILS = {
    "interaction_type": "call_details",
    "call": {"to_number": "", "from_number": "+15551112222"},
}


def _session(http, script):
    llm = FakeLLM(script)
    return RetellSession("retell-test", SETTINGS, llm.client, http=http), llm


def _text(out: list[dict]) -> str:
    return "".join(r.get("content", "") for r in out)


# ── greeting ─────────────────────────────────────────────────────────────────

async def test_greeting_on_first_turn(http, tenant):
    """Agent speaks first: empty transcript → greeting sent immediately."""
    session, _ = _session(http, [])
    await session.handle_event(CALL_DETAILS)

    out = await session.handle_event({
        "interaction_type": "response_required",
        "response_id": 0,
        "transcript": [],
    })

    assert len(out) == 1
    assert out[0]["response_type"] == "response"
    assert out[0]["response_id"] == 0
    assert out[0]["content_complete"] is True
    assert out[0]["content"]  # greeting is non-empty
    # No end_call or transfer on first turn
    assert "end_call" not in out[0]
    assert "transfer_number" not in out[0]


async def test_config_response_shape(http, tenant):
    """handle_event returns ping_pong with echoed timestamp."""
    session, _ = _session(http, [])
    out = await session.handle_event({"interaction_type": "ping_pong", "timestamp": 42})
    assert out == [{"response_type": "ping_pong", "timestamp": 42}]


async def test_update_only_ignored(http, tenant):
    """update_only events produce no response."""
    session, _ = _session(http, [])
    out = await session.handle_event({
        "interaction_type": "update_only",
        "transcript": [{"role": "user", "content": "hi"}],
    })
    assert out == []


# ── booking flow ──────────────────────────────────────────────────────────────

async def test_booking_flow(http, tenant):
    """Full routine booking: availability check → confirm → book → end_call."""

    def book(messages):
        w = last_tool_result(messages)["windows"][0]["window_start"]
        return call(
            "create_booking",
            customer_name="Maria Lopez", phone="5550001111", address="12 Oak St",
            job_type="opener_repair", problem_description="opener dead",
            urgency="routine", window_start=w,
        )

    session, llm = _session(http, [
        call("check_availability", urgency="routine"),
        say("I have Thursday 8 to 10 AM. Does that work?"),
        book,
        say("You're booked for Thursday 8 to 10 AM at 12 Oak St. Anything else?"),
        {"content": "Thanks, goodbye!", "tool_calls": [("end_call", {"summary": "opener booked"})]},
    ])
    await session.handle_event(CALL_DETAILS)

    # Turn 1: user describes problem
    out1 = await session.handle_event({
        "interaction_type": "response_required",
        "response_id": 1,
        "transcript": [
            {"role": "user", "content": "My opener stopped, name Maria Lopez, 12 Oak St"},
        ],
    })
    assert "Thursday" in _text(out1)

    # Turn 2: user confirms
    out2 = await session.handle_event({
        "interaction_type": "response_required",
        "response_id": 2,
        "transcript": [
            {"role": "user", "content": "My opener stopped, name Maria Lopez, 12 Oak St"},
            {"role": "agent", "content": "I have Thursday 8 to 10 AM. Does that work?"},
            {"role": "user", "content": "Yes that works"},
        ],
    })
    assert "booked" in _text(out2).lower() or "Thursday" in _text(out2)

    # Turn 3: user says done → end_call tool fires
    out3 = await session.handle_event({
        "interaction_type": "response_required",
        "response_id": 3,
        "transcript": [
            {"role": "user", "content": "My opener stopped, name Maria Lopez, 12 Oak St"},
            {"role": "agent", "content": "I have Thursday 8 to 10 AM. Does that work?"},
            {"role": "user", "content": "Yes that works"},
            {"role": "agent", "content": "You're booked for Thursday 8 to 10 AM at 12 Oak St. Anything else?"},
            {"role": "user", "content": "No that's all"},
        ],
    })
    final = out3[-1]
    assert final["content_complete"] is True
    assert final.get("end_call") is True

    await session.finish()

    # Booking must be persisted
    r = await http.get(f"/v1/tenants/{tenant}/bookings")
    assert len(r.json()) == 1


# ── emergency transfer ────────────────────────────────────────────────────────

async def test_emergency_transfer_sends_transfer_number(http, tenant):
    """transfer_to_oncall tool → transfer_number in the final response event."""
    session, _ = _session(http, [
        call("transfer_to_oncall", reason="car trapped, spring snapped", customer_name="John"),
        say("I'm connecting you to our on-call technician Dave now."),
    ])
    await session.handle_event(CALL_DETAILS)

    out = await session.handle_event({
        "interaction_type": "response_required",
        "response_id": 1,
        "transcript": [
            {"role": "user", "content": "The spring snapped and my car is trapped!"},
        ],
    })

    final = out[-1]
    assert final["content_complete"] is True
    assert "transfer_number" in final
    assert final["transfer_number"]  # non-empty on-call number

    # Triage hint should have been injected (SAFETY keyword matched)
    user_msg = [m for m in session.messages if m["role"] == "user"][-1]["content"]
    assert "SAFETY" in user_msg

    # Transcript stored without the triage hint text
    transcript = session.transcript()
    user_entries = [t for t in transcript if t["role"] == "user"]
    assert "[triage hint" not in user_entries[-1]["text"]


# ── end_call ──────────────────────────────────────────────────────────────────

async def test_end_call_flag_in_response(http, tenant):
    """end_call tool → end_call:True on the final Retell response event."""
    session, _ = _session(http, [
        {"content": "Goodbye, have a great day!",
         "tool_calls": [("end_call", {"summary": "caller done"})]},
    ])
    await session.handle_event(CALL_DETAILS)

    out = await session.handle_event({
        "interaction_type": "response_required",
        "response_id": 1,
        "transcript": [{"role": "user", "content": "That's all, thanks, bye"}],
    })

    assert any(r.get("end_call") is True for r in out)
    # Goodbye text should precede the end_call marker
    assert "Goodbye" in _text(out)

    await session.finish()
    r = await http.get(f"/v1/tenants/{tenant}/calls/{session.call.state.call_id}")
    # end_call with no booking/transfer → outcome defaults to "info" (see core/api.py)
    assert r.json()["outcome"] == "info"
