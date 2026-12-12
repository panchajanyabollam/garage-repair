"""Conversation state the agent graph reads and updates (BUILD_SPEC 8.1 `AgentState`).

Plain pydantic data so it can be stored between turns (memory now; Redis for multi-instance voice, phase 4).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.agent.llm.types import Msg, ToolCall


class Session(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    conversation_id: str
    tenant_id: str
    channel: str
    caller_phone: str | None = None
    lang: str = "en"
    ctx: dict[str, Any]
    known: dict[str, Any] | None = None  # lookup_contact result for the caller id
    triage_level: str = "routine"
    triage_reason: str = ""
    messages: list[Msg] = Field(default_factory=list)
    offered: dict[str, str | None] = Field(default_factory=dict)  # window_start -> hold token
    actions: list[dict[str, Any]] = Field(default_factory=list)  # every tool call and its outcome
    ended: bool = False
    outcome: str | None = None  # booked | callback | transferred | answered | cancelled | ...
    transfer: dict[str, Any] | None = None
    usage: list[dict[str, Any]] = Field(default_factory=list)
    turns: int = 0

    def tools_called(self) -> list[str]:
        return [a["tool"] for a in self.actions]

    def succeeded(self, tool: str) -> bool:
        return any(a["tool"] == tool and a["ok"] for a in self.actions)

    @property
    def upcoming_jobs(self) -> list[dict[str, Any]]:
        return list((self.known or {}).get("upcoming_jobs") or [])


class Turn(BaseModel):
    """Per-turn scratch state."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    user_text: str
    steps: int = 0
    pending: list[ToolCall] = Field(default_factory=list)
    said: list[str] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)  # transfer / end_call for the channel
