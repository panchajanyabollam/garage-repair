"""A scripted OpenAI-compatible /v1/chat/completions server, run in-process.

Tests exercise the real openai client and wire format without a model.
Each script step is either a dict response or a callable(messages) -> dict.
"""

from __future__ import annotations

import json
import uuid

import httpx
from fastapi import FastAPI, Request
from openai import AsyncOpenAI


def say(text: str) -> dict:
    return {"content": text}


def call(name: str, **args) -> dict:
    return {"tool_calls": [(name, args)]}


class FakeLLM:
    def __init__(self, script: list):
        self.script = list(script)
        self.requests: list[dict] = []
        app = FastAPI()

        @app.post("/v1/chat/completions")
        async def completions(req: Request):
            body = await req.json()
            self.requests.append(body)
            step = self.script.pop(0)
            if callable(step):
                step = step(body["messages"])
            msg = {"role": "assistant", "content": step.get("content")}
            if step.get("tool_calls"):
                msg["tool_calls"] = [{"id": f"call_{uuid.uuid4().hex[:8]}", "type": "function",
                                      "function": {"name": n, "arguments": json.dumps(a)}}
                                     for n, a in step["tool_calls"]]
            return {"id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
                    "choices": [{"index": 0, "message": msg,
                                 "finish_reason": "tool_calls" if step.get("tool_calls") else "stop"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}

        self.app = app
        self.client = AsyncOpenAI(base_url="http://llm/v1", api_key="x",
                                  http_client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app)))


def last_tool_result(messages: list[dict]) -> dict:
    return json.loads([m for m in messages if m["role"] == "tool"][-1]["content"])
