"""LLM layer: real SDKs against mocked HTTP streams, message conversion, router fallback, costs."""

from __future__ import annotations

import asyncio
import json

import anthropic
import httpx
import httpx2
import openai
import pytest

from app.agent.llm.anthropic_client import AnthropicLLM, to_anthropic_messages
from app.agent.llm.costs import cost_micros
from app.agent.llm.openai_client import OpenAILLM, to_openai_messages
from app.agent.llm.router import LLMRouter
from app.agent.llm.types import (
    Completion,
    FirstToken,
    LLMError,
    LLMUnavailable,
    Msg,
    TextDelta,
    ToolCall,
    ToolSpec,
    Usage,
)
from app.integrations.fakes.llm import FailingLLM

TOOLS = [ToolSpec("check_availability", "Get windows", {"type": "object", "properties": {}, "required": []})]


def sse(events: list[tuple[str | None, dict | str]]) -> bytes:
    out = []
    for name, data in events:
        body = data if isinstance(data, str) else json.dumps(data)
        out.append((f"event: {name}\n" if name else "") + f"data: {body}\n\n")
    return "".join(out).encode()


ANTHROPIC_STREAM = sse(
    [
        ("message_start", {"type": "message_start", "message": {
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "content": [],
            "stop_reason": None, "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 1, "cache_read_input_tokens": 100,
                      "cache_creation_input_tokens": 0}}}),
        ("content_block_start", {"type": "content_block_start", "index": 0,
                                 "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                 "delta": {"type": "text_delta", "text": "Let me check. "}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("content_block_start", {"type": "content_block_start", "index": 1, "content_block": {
            "type": "tool_use", "id": "toolu_1", "name": "check_availability", "input": {}}}),
        ("content_block_delta", {"type": "content_block_delta", "index": 1, "delta": {
            "type": "input_json_delta", "partial_json": "{\"preferred_date\": \"2030-01-02\"}"}}),
        ("content_block_stop", {"type": "content_block_stop", "index": 1}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                           "usage": {"output_tokens": 20}}),
        ("message_stop", {"type": "message_stop"}),
    ]
)  # fmt: skip


async def collect(it):
    return [ev async for ev in it]


async def test_anthropic_client_streams_text_and_tool_calls():
    seen: dict = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["body"] = json.loads(request.content)
        return httpx2.Response(200, content=ANTHROPIC_STREAM, headers={"content-type": "text/event-stream"})

    client = anthropic.AsyncAnthropic(
        api_key="test", http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)), max_retries=0
    )
    llm = AnthropicLLM(api_key="test", model="claude-haiku-5-5", client=client)
    events = await collect(
        llm.stream(system="SYS", messages=[Msg("user", "hi")], tools=TOOLS, max_tokens=300)
    )
    assert isinstance(events[0], FirstToken)
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Let me check. "]
    done = events[-1]
    assert isinstance(done, Completion)
    assert done.tool_calls == [ToolCall("toolu_1", "check_availability", {"preferred_date": "2030-01-02"})]
    assert done.stop_reason == "tool_use"
    assert done.usage.input_tokens == 110 and done.usage.cache_read_tokens == 100
    assert done.raw and done.raw[0] == "anthropic" and done.raw[1][1]["type"] == "tool_use"
    body = seen["body"]
    assert body["model"] == "claude-haiku-5-5" and body["stream"] is True
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["thinking"] == {"type": "disabled"} and body["output_config"] == {"effort": "low"}
    assert body["tools"][0]["eager_input_streaming"] is True
    assert "temperature" not in body


async def test_anthropic_errors_become_llm_errors():
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            529, json={"type": "error", "error": {"type": "overloaded_error", "message": "x"}}
        )

    client = anthropic.AsyncAnthropic(
        api_key="test", http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)), max_retries=0
    )
    llm = AnthropicLLM(api_key="test", model="m", client=client)
    with pytest.raises(LLMError):
        await collect(llm.stream(system="S", messages=[Msg("user", "hi")], tools=[], max_tokens=10))


def oai_chunk(delta: dict | None = None, finish: str | None = None, usage: dict | None = None) -> dict:
    return {
        "id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "gpt-x",
        "choices": [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish}],
        **({"usage": usage} if usage else {}),
    }  # fmt: skip


async def test_openai_client_streams_and_assembles_tool_call_arguments():
    stream = sse(
        [
            (None, oai_chunk({"role": "assistant", "content": "Okay. "})),
            (None, oai_chunk({"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                               "function": {"name": "end_call", "arguments": "{\"summ"}}]})),
            (None, oai_chunk({"tool_calls": [{"index": 0, "function": {"arguments": "ary\": \"done\"}"}}]})),
            (None, oai_chunk({}, finish="tool_calls")),
            (None, oai_chunk(None, usage={"prompt_tokens": 50, "completion_tokens": 7, "total_tokens": 57,
                                          "prompt_tokens_details": {"cached_tokens": 20}})),
            (None, "[DONE]"),
        ]
    )  # fmt: skip

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=stream, headers={"content-type": "text/event-stream"})

    client = openai.AsyncOpenAI(
        api_key="test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), max_retries=0
    )
    llm = OpenAILLM(api_key="test", model="gpt-x", client=client)
    events = await collect(llm.stream(system="S", messages=[Msg("user", "bye")], tools=TOOLS, max_tokens=50))
    done = events[-1]
    assert isinstance(done, Completion)
    assert done.text == "Okay. " and done.stop_reason == "tool_use"
    assert done.tool_calls == [ToolCall("call_1", "end_call", {"summary": "done"})]
    assert (done.usage.input_tokens, done.usage.output_tokens, done.usage.cache_read_tokens) == (50, 7, 20)


def test_message_conversion_groups_tool_results_and_system_notes():
    msgs = [
        Msg("assistant", "Hello!"),
        Msg("user", "my door broke"),
        Msg("system", "note 1"),
        Msg("system", "note 2"),
        Msg("assistant", "", tool_calls=[ToolCall("a", "x", {}), ToolCall("b", "y", {"k": 1})]),
        Msg("tool", '{"ok": true}', tool_call_id="a"),
        Msg("tool", '{"error": "no"}', tool_call_id="b", is_error=True),
    ]
    out = to_anthropic_messages(msgs)
    assert [m["role"] for m in out] == ["assistant", "user", "system", "assistant", "user"]
    assert out[2]["content"] == "note 1\nnote 2"
    assert [b["tool_use_id"] for b in out[4]["content"]] == ["a", "b"] and out[4]["content"][1]["is_error"]
    oai = to_openai_messages("SYS", msgs)
    assert oai[0] == {"role": "system", "content": "SYS"}
    assert [m["role"] for m in oai[1:]] == [
        "assistant",
        "user",
        "system",
        "system",
        "assistant",
        "tool",
        "tool",
    ]
    assert json.loads(oai[5]["tool_calls"][1]["function"]["arguments"]) == {"k": 1}


def test_anthropic_replays_native_blocks_byte_identical():
    raw = [{"type": "thinking", "thinking": "", "signature": "sig"}, {"type": "text", "text": "hi"}]
    out = to_anthropic_messages([Msg("user", "q"), Msg("assistant", "hi", raw=("anthropic", raw))])
    assert out[1]["content"] == raw


class _Scripted:
    name = "ok"
    model = "ok-model"

    async def stream(self, *, system, messages, tools, max_tokens):
        yield FirstToken()
        yield TextDelta("hello")
        yield Completion("hello", [], "end_turn", Usage("ok", "ok-model"))


class _DiesAfterText:
    name = "dies"
    model = "dies"

    async def stream(self, *, system, messages, tools, max_tokens):
        yield FirstToken()
        yield TextDelta("partial")
        raise LLMError("boom")


async def test_router_uses_primary_when_healthy():
    r = LLMRouter(_Scripted(), FailingLLM())
    events = await collect(r.stream(system="", messages=[], tools=[], max_tokens=5))
    assert isinstance(events[-1], Completion) and not events[-1].usage.fallback_used
    assert r.model == "ok-model"


async def test_router_falls_back_on_first_token_timeout():
    r = LLMRouter(FailingLLM("stall"), _Scripted(), first_token_timeout_s=0.05)
    events = await asyncio.wait_for(collect(r.stream(system="", messages=[], tools=[], max_tokens=5)), 2)
    assert events[-1].usage.fallback_used


async def test_router_does_not_retry_after_text_was_spoken():
    r = LLMRouter(_DiesAfterText(), _Scripted())
    with pytest.raises(LLMUnavailable):
        await collect(r.stream(system="", messages=[], tools=[], max_tokens=5))


async def test_router_raises_unavailable_when_both_fail():
    with pytest.raises(LLMUnavailable):
        await collect(
            LLMRouter(FailingLLM(), FailingLLM()).stream(system="", messages=[], tools=[], max_tokens=5)
        )
    with pytest.raises(LLMUnavailable):
        await collect(LLMRouter(FailingLLM(), None).stream(system="", messages=[], tools=[], max_tokens=5))


def test_costs_from_price_table():
    u = Usage(
        "anthropic", "claude-haiku-5-5", input_tokens=1_000_000, output_tokens=100_000, cache_read_tokens=0
    )
    assert cost_micros(u) == (150_000, True)  # $0.10 + $0.05
    cached = Usage("anthropic", "claude-haiku-5-5", input_tokens=1_000_000, cache_read_tokens=1_000_000)
    assert cost_micros(cached) == (10_000, True)
    assert cost_micros(Usage("x", "unknown-model", input_tokens=5)) == (0, False)
