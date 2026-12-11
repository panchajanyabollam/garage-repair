"""Agent loop against a scripted fake LLM: tools, triage hints, call logging."""

from fake_llm import FakeLLM, call, last_tool_result, say

from receptionist.agent.session import TextConversation
from receptionist.config import Settings
from receptionist.packs import load_pack

SETTINGS = Settings(llm_model="fake", llm_extra_body={"chat_template_kwargs": {"enable_thinking": False}})


async def start(http, tenant, script):
    llm = FakeLLM(script)
    conv = await TextConversation.start(tenant, "+15550001111", http=http, llm=llm.client, settings=SETTINGS)
    return conv, llm


async def test_routine_booking_flow(http, tenant):
    def book(messages):
        w = last_tool_result(messages)["windows"][0]["window_start"]
        return call("create_booking", customer_name="Maria Lopez", phone="5550001111", address="12 Oak St",
                    job_type="opener_repair", problem_description="opener dead", urgency="routine",
                    window_start=w)

    conv, llm = await start(http, tenant, [
        call("check_availability", urgency="routine"),
        say("I have Thursday 8 to 10 AM. Does that work?"),
        book,
        say("You're booked for Thursday 8 to 10 AM at 12 Oak St. Anything else?"),
        {"content": "Thanks for calling, goodbye!", "tool_calls": [("end_call", {"summary": "Maria booked opener repair"})]},
    ])
    assert "Thursday" in await conv.say("My opener stopped working, name Maria Lopez, 12 Oak St")
    assert "booked" in await conv.say("Yes that works")
    assert "goodbye" in await conv.say("No, that's all")
    assert conv.ended
    await conv.close()

    # tool specs carry the pack's job types and the thinking switch reaches the server
    req = llm.requests[0]
    job_enum = next(t for t in req["tools"] if t["function"]["name"] == "create_booking")[
        "function"]["parameters"]["properties"]["job_type"]["enum"]
    assert "broken_spring" in job_enum
    assert req["chat_template_kwargs"] == {"enable_thinking": False}

    logged = (await http.get(f"/v1/tenants/{tenant}/calls/{conv.call.state.call_id}")).json()
    assert logged["outcome"] == "booked"
    assert logged["summary"] == "Maria booked opener repair"
    assert logged["transcript"][0]["role"] == "assistant"  # greeting first
    assert len((await http.get(f"/v1/tenants/{tenant}/bookings")).json()) == 1


async def test_safety_emergency_gets_hint_and_transfers(http, tenant):
    conv, llm = await start(http, tenant, [
        call("transfer_to_oncall", reason="car trapped, spring snapped", customer_name="John"),
        say("I'm connecting you to our on-call technician Dave now."),
    ])
    reply = await conv.say("The spring snapped and my car is trapped inside!")
    assert "connecting" in reply
    user_msg = [m for m in llm.requests[0]["messages"] if m["role"] == "user"][-1]["content"]
    assert "likely SAFETY" in user_msg
    assert conv.call.state.transfer_to == "+15550100001" and conv.ended
    await conv.close()
    logged = (await http.get(f"/v1/tenants/{tenant}/calls/{conv.call.state.call_id}")).json()
    assert logged["outcome"] == "transferred"
    assert "triage hint" not in logged["transcript"][1]["text"]  # hint kept out of the log


async def test_tool_error_is_returned_to_model(http, tenant):
    conv, llm = await start(http, tenant, [
        call("create_booking", customer_name="A", phone="1", address="x", job_type="other",
             problem_description="y", urgency="routine", window_start="2030-01-01T03:17:00-06:00"),
        lambda msgs: say("Sorry, that time is gone. " + ("ERR" if "error" in last_tool_result(msgs) else "")),
    ])
    assert "ERR" in await conv.say("book me")
    await conv.close()


async def test_spanish_callback_and_think_tags_stripped(http, tenant):
    conv, _ = await start(http, tenant, [
        call("schedule_callback", customer_name="Carlos Ruiz", reason="new door quote", urgency="routine",
             preferred_time="mañana en la tarde"),
        say("<think>caller wants callback</think>Perfecto, le llamaremos mañana en la tarde."),
    ])
    reply = await conv.say("Quiero un presupuesto, llámenme mañana")
    assert reply == "Perfecto, le llamaremos mañana en la tarde."
    await conv.close()
    cbs = (await http.get(f"/v1/tenants/{tenant}/callbacks")).json()
    assert cbs[0]["phone"] == "+15550001111"  # filled from caller ID


def test_pack_triage_en_es():
    pack = load_pack("garage_doors")
    assert pack.triage_text("my car is trapped")[0] == "safety"
    assert pack.triage_text("mi carro atrapado en el garaje")[0] == "safety"
    assert pack.triage_text("the door won't close")[0] == "urgent"
    assert pack.triage_text("se rompió el resorte")[0] == "urgent"
    assert pack.triage_text("it is a bit noisy") is None
