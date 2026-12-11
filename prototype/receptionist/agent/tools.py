"""Agent tools. Each one is a thin, typed wrapper over a core API call.

The same specs and executor serve both channels:
  * text chat: receptionist.agent.session runs the tool loop itself;
  * voice: receptionist.voice.pipeline registers execute() with Pipecat.
Errors come back to the model as {"error": ...} so it can recover in-conversation
(offer another window, fall back to a callback) instead of crashing the call.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..packs import VerticalPack
from .core_client import CoreClient, CoreError

URGENCY = {"type": "string", "enum": ["safety", "urgent", "routine"]}


def tool_specs(pack: VerticalPack) -> list[dict]:
    """OpenAI-format function specs; job types come from the vertical pack."""
    def fn(name, description, props, required):
        return {"type": "function", "function": {
            "name": name, "description": description,
            "parameters": {"type": "object", "properties": props, "required": required}}}

    person = {
        "customer_name": {"type": "string"},
        "phone": {"type": "string", "description": "Callback number, digits only is fine"},
    }
    return [
        fn("check_availability",
           "Get the next open appointment windows. Call this before offering any time.",
           {"urgency": URGENCY,
            "preferred_date": {"type": "string", "description": "YYYY-MM-DD, only if the caller asked for a day"}},
           ["urgency"]),
        fn("create_booking",
           "Book a technician visit in a window returned by check_availability. "
           "Only call after the caller agreed to the window and you have name, phone and address.",
           {**person,
            "address": {"type": "string"},
            "job_type": {"type": "string", "enum": pack.job_codes},
            "problem_description": {"type": "string"},
            "urgency": URGENCY,
            "window_start": {"type": "string", "description": "The exact window_start value from check_availability"}},
           ["customer_name", "phone", "address", "job_type", "problem_description", "urgency", "window_start"]),
        fn("schedule_callback",
           "Ask the office to call the customer back (caller prefers a call, or no window fits, or transfer failed).",
           {**person,
            "reason": {"type": "string"},
            "urgency": URGENCY,
            "preferred_time": {"type": "string", "description": "When the caller wants the call, in their words"}},
           ["customer_name", "phone", "reason", "urgency"]),
        fn("transfer_to_oncall",
           "Connect the caller live to the on-call technician. Use for safety emergencies, "
           "and for urgent problems when the office is closed. Tell the caller you are connecting them first.",
           {**person, "reason": {"type": "string"}},
           ["reason"]),
        fn("end_call",
           "Hang up. Call only after you said goodbye and the caller has nothing else.",
           {"summary": {"type": "string", "description": "One or two sentences for the office: who, what, outcome"}},
           ["summary"]),
    ]


@dataclass
class CallState:
    """What happened on this call, as seen by the tools."""
    call_id: str
    caller_number: str = ""
    triage_level: str = ""
    transfer_to: str | None = None
    ended: bool = False
    summary: str = ""
    tool_log: list[dict] = field(default_factory=list)


class ToolExecutor:
    def __init__(self, core: CoreClient, state: CallState):
        self.core, self.state = core, state

    async def execute(self, name: str, args: dict[str, Any] | str) -> dict:
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except json.JSONDecodeError:
                return {"error": "arguments were not valid JSON; try again"}
        try:
            result = await self._dispatch(name, dict(args))
        except CoreError as e:
            result = {"error": e.detail}
        except TypeError as e:  # missing / unexpected arguments from the model
            result = {"error": f"bad arguments: {e}"}
        self.state.tool_log.append({"tool": name, "args": args, "result": result})
        return result

    async def _dispatch(self, name: str, a: dict) -> dict:
        s = self.state
        if a.get("urgency") in ("safety", "urgent", "routine"):
            # Keep the most severe triage level seen on the call.
            order = ["", "routine", "urgent", "safety"]
            if order.index(a["urgency"]) > order.index(s.triage_level):
                s.triage_level = a["urgency"]
        if name == "check_availability":
            return await self.core.availability(a.get("urgency", "routine"), a.get("preferred_date") or None)
        if name == "create_booking":
            return await self.core.create_booking(call_id=s.call_id, **a)
        if name == "schedule_callback":
            a.setdefault("phone", s.caller_number)
            return await self.core.create_callback(call_id=s.call_id, **a)
        if name == "transfer_to_oncall":
            r = await self.core.transfer(call_id=s.call_id, reason=a.get("reason", ""),
                                         customer_name=a.get("customer_name", ""),
                                         phone=a.get("phone", s.caller_number))
            s.transfer_to = r["transfer_to"]
            return {"status": "connecting", "technician_name": r["technician_name"]}
        if name == "end_call":
            s.ended, s.summary = True, a.get("summary", "")
            return {"status": "ending"}
        return {"error": f"unknown tool {name}"}
