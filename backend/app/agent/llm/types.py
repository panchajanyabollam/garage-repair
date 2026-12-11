"""Provider-neutral LLM types (BUILD_SPEC 8.5).

The agent speaks only these types. Each provider client converts them to its own wire format, so the
router can fall back from Claude to OpenAI mid-conversation without the graph noticing.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

Role = Literal["user", "assistant", "tool", "system"]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class Msg:
    """One conversation message.

    `role="system"` is an operator note added mid-conversation (triage hint, call context); it is part of
    the model's history but never of the saved transcript. `raw` keeps a provider's native content blocks
    (e.g. Claude thinking blocks) so a turn replayed to the same provider is byte-identical.
    """

    role: Role
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    is_error: bool = False
    raw: tuple[str, list[dict[str, Any]]] | None = None  # (provider name, native content blocks)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema object


@dataclass
class Usage:
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    first_token_ms: int | None = None
    latency_ms: int = 0
    fallback_used: bool = False


@dataclass(frozen=True)
class FirstToken:
    """Emitted when the model starts producing content (text or a tool call): the router's timeout clock."""


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass
class Completion:
    text: str
    tool_calls: list[ToolCall]
    stop_reason: str
    usage: Usage
    raw: tuple[str, list[dict[str, Any]]] | None = None

    def as_message(self) -> Msg:
        return Msg(role="assistant", content=self.text, tool_calls=list(self.tool_calls), raw=self.raw)


LLMEvent = FirstToken | TextDelta | Completion


class LLMError(Exception):
    """A provider failed in a way worth retrying on the fallback (timeout, 5xx, overload, network)."""


class LLMUnavailable(LLMError):
    """Primary and fallback both failed. The agent says a fixed line and records a callback."""


class LLMClient(Protocol):
    name: str
    model: str

    def stream(
        self, *, system: str, messages: list[Msg], tools: list[ToolSpec], max_tokens: int
    ) -> AsyncIterator[LLMEvent]:
        """Yield FirstToken once, TextDelta chunks, and exactly one Completion last."""
        ...
