"""Retell wire formats as Pydantic models (BUILD_SPEC 9.3). Pure data: no I/O, no app imports.

Sources (checked 2026-12-11): https://docs.retellai.com/api-references/llm-websocket,
features/inbound-call-webhook, features/webhook-overview, features/secure-webhook.

Unknown fields are ignored (`extra="ignore"`) so a Retell release that adds fields never breaks a call.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class _Msg(BaseModel):
    model_config = ConfigDict(extra="ignore")


# --- LLM WebSocket: Retell -> us (`interaction_type`) -------------------------------------------


class Utterance(_Msg):
    role: Literal["agent", "user"]
    content: str = ""


class PingPongIn(_Msg):
    interaction_type: Literal["ping_pong"]
    timestamp: int


class CallDetails(_Msg):
    interaction_type: Literal["call_details"]
    call: dict[str, Any]


class UpdateOnly(_Msg):
    interaction_type: Literal["update_only"]
    transcript: list[Utterance] = Field(default_factory=list)
    turntaking: Literal["agent_turn", "user_turn"] | None = None


class ResponseRequired(_Msg):
    interaction_type: Literal["response_required"]
    response_id: int
    transcript: list[Utterance] = Field(default_factory=list)


class ReminderRequired(_Msg):
    interaction_type: Literal["reminder_required"]
    response_id: int
    transcript: list[Utterance] = Field(default_factory=list)


RetellInbound = Annotated[
    PingPongIn | CallDetails | UpdateOnly | ResponseRequired | ReminderRequired,
    Field(discriminator="interaction_type"),
]
_inbound = TypeAdapter(RetellInbound)


def parse_ws(data: str | bytes | dict[str, Any]) -> RetellInbound | None:
    """Parse one frame. Unknown interaction types return None (ignored, never fatal)."""
    obj = json.loads(data) if isinstance(data, str | bytes) else data
    if obj.get("interaction_type") not in (
        "ping_pong",
        "call_details",
        "update_only",
        "response_required",
        "reminder_required",
    ):
        return None
    return _inbound.validate_python(obj)


# --- LLM WebSocket: us -> Retell (`response_type`) ----------------------------------------------


class ConfigBody(_Msg):
    auto_reconnect: bool = True
    call_details: bool = True
    transcript_with_tool_calls: bool = False


class ConfigOut(_Msg):
    response_type: Literal["config"] = "config"
    config: ConfigBody = Field(default_factory=ConfigBody)


class PingPongOut(_Msg):
    response_type: Literal["ping_pong"] = "ping_pong"
    timestamp: int


class ResponseOut(_Msg):
    """A chunk of the agent's reply. Chunks of one reply share `response_id`; the last has
    `content_complete=true`. `end_call` / `transfer_number` act after the content is spoken."""

    response_type: Literal["response"] = "response"
    response_id: int
    content: str = ""
    content_complete: bool = False
    no_interruption_allowed: bool | None = None
    end_call: bool | None = None
    transfer_number: str | None = None


class AgentConfigPatch(_Msg):
    responsiveness: float | None = None
    interruption_sensitivity: float | None = None
    reminder_trigger_ms: int | None = None
    reminder_max_count: int | None = None


class UpdateAgentOut(_Msg):
    response_type: Literal["update_agent"] = "update_agent"
    agent_config: AgentConfigPatch


def dump(msg: BaseModel) -> str:
    return msg.model_dump_json(exclude_none=True)


# --- call_inbound webhook -----------------------------------------------------------------------


class CallInbound(_Msg):
    call_id: str | None = None
    agent_id: str | None = None
    agent_version: int | None = None
    from_number: str
    to_number: str
    custom_sip_headers: dict[str, str] | None = None


class InboundWebhook(_Msg):
    event: Literal["call_inbound"]
    call_inbound: CallInbound
    event_timestamp: int | None = None


class InboundDecision(_Msg):
    reject: bool | None = None
    override_agent_id: str | None = None
    override_agent_version: int | None = None
    dynamic_variables: dict[str, str] | None = None
    metadata: dict[str, Any] | None = None


class InboundResponse(_Msg):
    call_inbound: InboundDecision


# --- lifecycle webhooks (call_started, call_ended, call_analyzed, transfer_*) ---------------------


CallEventName = Literal[
    "call_started",
    "call_ended",
    "call_analyzed",
    "transcript_updated",
    "transfer_started",
    "transfer_bridged",
    "transfer_cancelled",
    "transfer_ended",
]


class RetellCall(_Msg):
    call_id: str
    call_type: str | None = None
    agent_id: str | None = None
    direction: Literal["inbound", "outbound"] | None = None
    from_number: str | None = None
    to_number: str | None = None
    call_status: str | None = None
    metadata: dict[str, Any] | None = None
    retell_llm_dynamic_variables: dict[str, Any] | None = None
    start_timestamp: int | None = None
    end_timestamp: int | None = None
    duration_ms: int | None = None
    disconnection_reason: str | None = None
    transcript: str | None = None
    transcript_object: list[dict[str, Any]] | None = None
    recording_url: str | None = None
    call_analysis: dict[str, Any] | None = None
    call_cost: dict[str, Any] | None = None


class CallEvent(_Msg):
    event: CallEventName
    call: RetellCall
    transfer_destination: dict[str, Any] | str | None = None
    transfer_option: dict[str, Any] | None = None

    def idempotency_key(self) -> str:
        """Docs: dedupe on event + call_id; transfers add start_timestamp (several per call)."""
        base = f"retell:{self.event}:{self.call.call_id}"
        if self.event.startswith("transfer_"):
            dest = self.transfer_destination
            number = dest.get("number") if isinstance(dest, dict) else dest
            return f"{base}:{number or ''}:{self.call.start_timestamp or ''}"
        return base
