"""Claude via the official Anthropic SDK (primary model, BUILD_SPEC 8.5).

- Streaming (`messages.stream`), text deltas forwarded as they arrive.
- Prompt caching: the static system prompt carries a breakpoint, and top-level automatic caching covers the
  growing conversation prefix. Per-call facts go in mid-conversation `system` messages, not the system
  prompt, so the cached prefix stays byte-stable.
- Live turns run with thinking off and low effort (latency); both are settings.
- No sampling parameters: current models reject non-default temperature/top_p.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Any, cast

import anthropic

from app.agent.llm.types import (
    Completion,
    FirstToken,
    LLMError,
    LLMEvent,
    Msg,
    TextDelta,
    ToolCall,
    ToolSpec,
    Usage,
)

PROVIDER = "anthropic"


def to_anthropic_messages(messages: list[Msg]) -> list[dict[str, Any]]:
    """Neutral messages -> Messages API `messages`.

    Tool results are grouped into one user message (parallel calls must be answered together); adjacent
    system notes are merged (a mid-conversation system message must follow a user turn).
    """
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": m.tool_call_id,
                "content": m.content,
                **({"is_error": True} if m.is_error else {}),
            }
            prev = out[-1] if out else None
            if (
                prev
                and prev["role"] == "user"
                and isinstance(prev["content"], list)
                and all(b.get("type") == "tool_result" for b in prev["content"])
            ):
                prev["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        elif m.role == "assistant":
            if m.raw and m.raw[0] == PROVIDER:
                out.append({"role": "assistant", "content": m.raw[1]})
                continue
            blocks: list[dict[str, Any]] = []
            if m.content:
                blocks.append({"type": "text", "text": m.content})
            blocks += [
                {"type": "tool_use", "id": c.id, "name": c.name, "input": c.args} for c in m.tool_calls
            ]
            if blocks:
                out.append({"role": "assistant", "content": blocks})
        elif m.role == "system":
            if out and out[-1]["role"] == "system":
                out[-1]["content"] += "\n" + m.content
            elif out:  # never first: it must follow a user turn
                out.append({"role": "system", "content": m.content})
        else:
            out.append({"role": "user", "content": m.content})
    return out


def to_anthropic_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "name": t.name,
            "description": t.description,
            "input_schema": t.parameters,
            # Inputs stream as generated; the agent validates every tool input itself before running it.
            "eager_input_streaming": True,
        }
        for t in tools
    ]


class AnthropicLLM:
    name = PROVIDER

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        effort: str = "low",
        thinking: str = "disabled",
        timeout_s: float = 20.0,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        self.model = model
        self.effort = effort
        self.thinking = thinking
        # The router owns retries (fallback to the other provider), so the SDK does not retry.
        self.client = client or anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout_s, max_retries=0)

    async def stream(
        self, *, system: str, messages: list[Msg], tools: list[ToolSpec], max_tokens: int
    ) -> AsyncIterator[LLMEvent]:
        started = time.monotonic()
        first_ms: int | None = None
        try:
            async with self.client.messages.stream(
                model=self.model,
                max_tokens=max_tokens,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                # plain dicts in the documented wire shape; the SDK's TypedDicts are stricter than needed
                messages=cast(Any, to_anthropic_messages(messages)),
                tools=cast(Any, to_anthropic_tools(tools)),
                thinking=cast(Any, {"type": self.thinking}),
                output_config=cast(Any, {"effort": self.effort}),
                cache_control={"type": "ephemeral"},
            ) as stream:
                async for event in stream:
                    if event.type == "content_block_start" and first_ms is None:
                        first_ms = int((time.monotonic() - started) * 1000)
                        yield FirstToken()
                    elif event.type == "text":
                        yield TextDelta(event.text)
                final = await stream.get_final_message()
        except anthropic.APIError as exc:  # timeouts, 5xx, overload, network, and request errors
            raise LLMError(f"anthropic: {type(exc).__name__}") from exc
        except ValueError as exc:  # tool input JSON the SDK could not parse at all
            raise LLMError("anthropic: unparseable tool input") from exc

        if final.stop_reason == "refusal":
            raise LLMError("anthropic: refusal")
        text = "".join(b.text for b in final.content if b.type == "text")
        calls = [
            ToolCall(id=b.id, name=b.name, args=dict(b.input) if isinstance(b.input, dict) else {})
            for b in final.content
            if b.type == "tool_use"
        ]
        u = final.usage
        cache_read, cache_write = u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0
        yield Completion(
            text=text,
            tool_calls=calls,
            stop_reason=final.stop_reason or "end_turn",
            usage=Usage(
                provider=PROVIDER,
                model=self.model,
                # normalized to total prompt tokens (Anthropic reports cache reads/writes separately)
                input_tokens=u.input_tokens + cache_read + cache_write,
                output_tokens=u.output_tokens,
                cache_read_tokens=cache_read,
                cache_write_tokens=cache_write,
                first_token_ms=first_ms,
                latency_ms=int((time.monotonic() - started) * 1000),
            ),
            raw=(PROVIDER, [b.model_dump(mode="json", exclude_none=True) for b in final.content]),
        )
