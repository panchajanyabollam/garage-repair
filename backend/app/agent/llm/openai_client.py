"""OpenAI fallback (BUILD_SPEC 8.5): Chat Completions, streamed, same neutral types as Claude."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any, cast

import openai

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

PROVIDER = "openai"


def to_openai_messages(system: str, messages: list[Msg]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [{"role": "system", "content": system}]
    for m in messages:
        if m.role == "tool":
            out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content})
        elif m.role == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": m.content or None}
            if m.tool_calls:
                msg["tool_calls"] = [
                    {
                        "id": c.id,
                        "type": "function",
                        "function": {"name": c.name, "arguments": json.dumps(c.args)},
                    }
                    for c in m.tool_calls
                ]
            if msg["content"] or m.tool_calls:
                out.append(msg)
        else:
            out.append({"role": m.role, "content": m.content})
    return out


def to_openai_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
        }
        for t in tools
    ]


class OpenAILLM:
    name = PROVIDER

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_s: float = 20.0,
        client: openai.AsyncOpenAI | None = None,
    ) -> None:
        self.model = model
        self.client = client or openai.AsyncOpenAI(api_key=api_key, timeout=timeout_s, max_retries=0)

    async def stream(
        self, *, system: str, messages: list[Msg], tools: list[ToolSpec], max_tokens: int
    ) -> AsyncIterator[LLMEvent]:
        started = time.monotonic()
        first_ms: int | None = None
        text: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        finish = "stop"
        usage_in = usage_out = cached = 0
        try:
            stream = await self.client.chat.completions.create(
                model=self.model,
                messages=cast(Any, to_openai_messages(system, messages)),
                tools=cast(Any, to_openai_tools(tools)),
                max_completion_tokens=max_tokens,
                stream=True,
                stream_options={"include_usage": True},
            )
            async for chunk in stream:
                if chunk.usage:
                    usage_in = chunk.usage.prompt_tokens
                    usage_out = chunk.usage.completion_tokens
                    details = chunk.usage.prompt_tokens_details
                    cached = (details.cached_tokens or 0) if details else 0
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                delta = choice.delta
                if (delta.content or delta.tool_calls) and first_ms is None:
                    first_ms = int((time.monotonic() - started) * 1000)
                    yield FirstToken()
                if delta.content:
                    text.append(delta.content)
                    yield TextDelta(delta.content)
                for tc in delta.tool_calls or []:
                    slot = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function and tc.function.name:
                        slot["name"] = tc.function.name
                    if tc.function and tc.function.arguments:
                        slot["arguments"] += tc.function.arguments
                if choice.finish_reason:
                    finish = choice.finish_reason
        except openai.APIError as exc:
            raise LLMError(f"openai: {type(exc).__name__}") from exc

        tool_calls: list[ToolCall] = []
        for slot in (calls[i] for i in sorted(calls)):
            try:
                args = json.loads(slot["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {"_invalid_json": slot["arguments"]}
            tool_calls.append(
                ToolCall(id=slot["id"], name=slot["name"], args=args if isinstance(args, dict) else {})
            )
        yield Completion(
            text="".join(text),
            tool_calls=tool_calls,
            stop_reason={"stop": "end_turn", "tool_calls": "tool_use", "length": "max_tokens"}.get(
                finish, finish
            ),
            usage=Usage(
                provider=PROVIDER,
                model=self.model,
                input_tokens=usage_in,
                output_tokens=usage_out,
                cache_read_tokens=cached,
                first_token_ms=first_ms,
                latency_ms=int((time.monotonic() - started) * 1000),
            ),
        )
