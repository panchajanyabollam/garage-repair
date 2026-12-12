"""FakeRetell (BUILD_SPEC 9.7): an in-memory Retell REST API plus a driver for the Custom LLM WebSocket.

- `FakeRetellAPI` records agents, Retell LLMs, numbers and calls like the real API, so the provisioner,
  web-call endpoint and reconciliation job run without an account.
- `FakeRetellCall` plays Retell's side of the LLM WebSocket against our `RetellLLMSession`: it sends
  `call_details`, `response_required` with a growing transcript, `ping_pong`, and collects our responses
  the way Retell would (chunks joined per `response_id`, stale ids ignored).
"""

from __future__ import annotations

import itertools
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.integrations.telephony.retell_api import RetellAPIError


@dataclass
class FakeRetellAPI:
    agents: dict[str, dict[str, Any]] = field(default_factory=dict)
    llms: dict[str, dict[str, Any]] = field(default_factory=dict)
    numbers: dict[str, dict[str, Any]] = field(default_factory=dict)
    calls: dict[str, dict[str, Any]] = field(default_factory=dict)
    web_calls: list[dict[str, Any]] = field(default_factory=list)
    outbound_calls: list[dict[str, Any]] = field(default_factory=list)
    sms: list[dict[str, Any]] = field(default_factory=list)
    unavailable_area_codes: set[int] = field(default_factory=set)
    log: list[tuple[str, Any]] = field(default_factory=list)
    _ids: itertools.count[int] = field(default_factory=lambda: itertools.count(1))

    def _id(self, prefix: str) -> str:
        # Unique across runs: call ids and numbers are globally unique columns in our database.
        return f"{prefix}_{next(self._ids):04d}{uuid.uuid4().hex[:12]}"

    async def create_agent(self, body: dict[str, Any]) -> dict[str, Any]:
        self.log.append(("create_agent", body))
        if "response_engine" not in body or "voice_id" not in body:
            raise RetellAPIError(422, "response_engine and voice_id are required")
        agent = {**body, "agent_id": self._id("agent"), "version": 0}
        self.agents[agent["agent_id"]] = agent
        return agent

    async def update_agent(self, agent_id: str, body: dict[str, Any]) -> dict[str, Any]:
        self.log.append(("update_agent", (agent_id, body)))
        if agent_id not in self.agents:
            raise RetellAPIError(404, "agent not found")
        agent = self.agents[agent_id]
        agent.update(body)
        agent["version"] += 1
        return agent

    async def create_retell_llm(self, body: dict[str, Any]) -> dict[str, Any]:
        self.log.append(("create_retell_llm", body))
        if body.get("start_speaker") not in ("user", "agent"):
            raise RetellAPIError(422, "start_speaker is required")
        llm = {**body, "llm_id": self._id("llm"), "version": 0}
        self.llms[llm["llm_id"]] = llm
        return llm

    async def update_retell_llm(self, llm_id: str, body: dict[str, Any]) -> dict[str, Any]:
        self.log.append(("update_retell_llm", (llm_id, body)))
        if llm_id not in self.llms:
            raise RetellAPIError(404, "llm not found")
        self.llms[llm_id].update(body)
        self.llms[llm_id]["version"] += 1
        return self.llms[llm_id]

    async def create_phone_number(self, body: dict[str, Any]) -> dict[str, Any]:
        self.log.append(("create_phone_number", body))
        area = int(body.get("area_code") or 415)
        if area in self.unavailable_area_codes:
            raise RetellAPIError(400, f"no numbers available in area code {area}")
        e164 = f"+1{area}{uuid.uuid4().int % 10**7:07d}"
        num = {**body, "phone_number": e164, "phone_number_type": "retell-number", "area_code": area}
        self.numbers[e164] = num
        return num

    async def update_phone_number(self, e164: str, body: dict[str, Any]) -> dict[str, Any]:
        self.log.append(("update_phone_number", (e164, body)))
        if e164 not in self.numbers:
            raise RetellAPIError(404, "number not found")
        self.numbers[e164].update(body)
        return self.numbers[e164]

    async def delete_phone_number(self, e164: str) -> None:
        self.log.append(("delete_phone_number", e164))
        self.numbers.pop(e164, None)

    def add_call(self, **call: Any) -> dict[str, Any]:
        """Test helper: a call Retell handled (e.g. on the fallback agent while we were down)."""
        call.setdefault("call_id", self._id("call"))
        call.setdefault("call_type", "phone_call")
        call.setdefault("direction", "inbound")
        call.setdefault("call_status", "ended")
        call.setdefault("start_timestamp", int(time.time() * 1000))
        self.calls[call["call_id"]] = call
        return call

    async def list_calls(self, body: dict[str, Any]) -> dict[str, Any]:
        self.log.append(("list_calls", body))
        crit = body.get("filter_criteria") or {}
        rng = (crit.get("start_timestamp") or {}).get("value") or [0, 2**62]
        to = ((crit.get("to_number") or {}).get("value")) or None
        items = [
            {k: v for k, v in c.items() if k not in ("transcript", "transcript_object")}
            for c in self.calls.values()
            if rng[0] <= c["start_timestamp"] <= rng[1] and (to is None or c.get("to_number") == to)
        ]
        items.sort(key=lambda c: c["start_timestamp"])
        return {"items": items[: body.get("limit", 50)], "has_more": False}

    async def get_call(self, call_id: str) -> dict[str, Any]:
        if call_id not in self.calls:
            raise RetellAPIError(404, "call not found")
        return self.calls[call_id]

    async def create_web_call(self, body: dict[str, Any]) -> dict[str, Any]:
        self.log.append(("create_web_call", body))
        if not body.get("agent_id"):
            raise RetellAPIError(422, "agent_id is required")
        call_id = self._id("call")
        self.web_calls.append({**body, "call_id": call_id})
        return {
            "call_id": call_id,
            "access_token": f"fake-access-{call_id}",
            "transport": "gateway",
            "ice_servers": [],
            "expires_at": int(time.time() * 1000) + 30_000,
        }

    async def create_phone_call(self, body: dict[str, Any]) -> dict[str, Any]:
        self.log.append(("create_phone_call", body))
        if not body.get("from_number") or not body.get("to_number"):
            raise RetellAPIError(422, "from_number and to_number are required")
        if not str(body["to_number"]).startswith("+1"):
            raise RetellAPIError(400, "only US numbers are supported as destination")
        call_id = self._id("call")
        self.outbound_calls.append({**body, "call_id": call_id})
        return {
            "call_id": call_id,
            "call_type": "phone_call",
            "direction": "outbound",
            "call_status": "registered",
        }

    async def create_sms_chat(self, body: dict[str, Any]) -> dict[str, Any]:
        self.log.append(("create_sms_chat", body))
        if not body.get("from_number") or not body.get("to_number"):
            raise RetellAPIError(422, "from_number and to_number are required")
        self.sms.append(body)
        return {
            "chat_id": self._id("chat"),
            "agent_id": body.get("override_agent_id") or "",
            "chat_status": "ongoing",
        }

    async def list_phone_numbers(self) -> list[dict[str, Any]]:
        return list(self.numbers.values())

    async def count_phone_numbers(self) -> int:
        return len(self.numbers)

    async def list_voices(self) -> list[dict[str, Any]]:
        return [
            {"voice_id": "retell-Cimo", "voice_name": "Cimo", "provider": "platform"},
            {"voice_id": "retell-default-es", "voice_name": "Fake ES", "provider": "fake"},
        ]

    async def delete_agent(self, agent_id: str) -> None:
        self.log.append(("delete_agent", agent_id))
        self.agents.pop(agent_id, None)

    async def delete_retell_llm(self, llm_id: str) -> None:
        self.log.append(("delete_retell_llm", llm_id))
        self.llms.pop(llm_id, None)

    async def aclose(self) -> None:
        return None


# --- WebSocket driver ------------------------------------------------------------------------------

Send = Callable[[str], Awaitable[None]]


@dataclass
class Reply:
    response_id: int
    raw: str = ""
    complete: bool = False
    end_call: bool = False
    transfer_number: str | None = None

    @property
    def text(self) -> str:
        return " ".join(self.raw.split())


@dataclass
class FakeRetellCall:
    """Retell's half of one Custom LLM WebSocket call. `session.receive(frame)` is our handler."""

    call_id: str
    from_number: str = "+13125550100"
    to_number: str = "+13125550199"
    metadata: dict[str, Any] = field(default_factory=dict)
    transcript: list[dict[str, str]] = field(default_factory=list)
    frames: list[dict[str, Any]] = field(default_factory=list)  # everything our server sent
    replies: dict[int, Reply] = field(default_factory=dict)
    next_response_id: int = 1

    async def on_server_frame(self, raw: str) -> None:
        """Pass as the session's `send`. Mirrors how Retell assembles a reply from chunks."""
        msg = json.loads(raw)
        self.frames.append(msg)
        if msg.get("response_type") != "response":
            return
        rid = msg["response_id"]
        rep = self.replies.setdefault(rid, Reply(rid))
        rep.raw += msg.get("content", "")  # Retell concatenates chunk content as-is
        rep.complete = rep.complete or bool(msg.get("content_complete"))
        rep.end_call = rep.end_call or bool(msg.get("end_call"))
        rep.transfer_number = msg.get("transfer_number") or rep.transfer_number
        # Only the newest reply is spoken; Retell drops chunks for superseded response ids.
        if msg.get("content_complete") and rid == self.next_response_id - 1 and rep.text:
            self.transcript.append({"role": "agent", "content": rep.text})

    def call_details(self) -> dict[str, Any]:
        return {
            "interaction_type": "call_details",
            "call": {
                "call_id": self.call_id,
                "call_type": "phone_call",
                "direction": "inbound",
                "from_number": self.from_number,
                "to_number": self.to_number,
                "metadata": self.metadata,
            },
        }

    def say(self, text: str, *, reminder: bool = False) -> dict[str, Any]:
        """The caller says `text`; returns the `response_required` frame (consumes a response_id)."""
        if text:
            self.transcript.append({"role": "user", "content": text})
        rid = self.next_response_id
        self.next_response_id += 1
        return {
            "interaction_type": "reminder_required" if reminder else "response_required",
            "response_id": rid,
            "transcript": list(self.transcript),
        }

    def reply(self, response_id: int) -> Reply:
        return self.replies.get(response_id) or Reply(response_id)

    @property
    def greeting(self) -> str:
        return self.reply(0).text

    def all_text(self) -> str:
        return " ".join(r.text for _, r in sorted(self.replies.items()))
