"""Call setup shared by both channels, plus the text-chat conversation loop."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

import httpx
from openai import AsyncOpenAI

from ..config import Settings, get_settings
from ..packs import VerticalPack, load_pack
from .core_client import CoreClient, make_http
from .prompt import greeting, system_prompt, triage_hint
from .tools import CallState, ToolExecutor, tool_specs

THINK_RE = re.compile(r"<think>.*?</think>\s*", re.S)


@dataclass
class PreparedCall:
    """Everything a channel needs to run one call for one tenant."""
    ctx: dict
    pack: VerticalPack
    core: CoreClient
    state: CallState
    tools: ToolExecutor
    system: str
    greeting: str
    tool_specs: list[dict]

    async def finish(self, transcript: list[dict]):
        """Write the outcome, summary and transcript to the call log."""
        await self.core.update_call(
            self.state.call_id, ended=True, transcript=transcript,
            summary=self.state.summary or None, triage_level=self.state.triage_level or None,
        )


async def prepare_call(tenant_id: str, channel: str, caller_number: str = "", provider_call_id: str = "",
                       http: httpx.AsyncClient | None = None, lang: str = "en") -> PreparedCall:
    core = CoreClient(tenant_id, http or make_http())
    ctx = await core.context()
    pack = load_pack(ctx["vertical_pack"])
    call_id = await core.start_call(channel, caller_number, provider_call_id)
    state = CallState(call_id=call_id, caller_number=caller_number)
    return PreparedCall(
        ctx=ctx, pack=pack, core=core, state=state, tools=ToolExecutor(core, state),
        system=system_prompt(ctx, pack, caller_number, channel),
        greeting=greeting(ctx, pack, lang), tool_specs=tool_specs(pack),
    )


def make_llm(settings: Settings | None = None) -> AsyncOpenAI:
    s = settings or get_settings()
    return AsyncOpenAI(base_url=s.llm_base_url, api_key=s.llm_api_key, timeout=s.llm_timeout_s, max_retries=1)


class TextConversation:
    """Runs the tool-calling loop for the text channel.

    Voice uses Pipecat's own loop with the same prompt, tools and executor.
    """

    def __init__(self, call: PreparedCall, llm: AsyncOpenAI, settings: Settings | None = None):
        self.call, self.llm = call, llm
        self.settings = settings or get_settings()
        self.messages: list[dict] = [{"role": "system", "content": call.system},
                                     {"role": "assistant", "content": call.greeting}]
        self.latencies_ms: list[int] = []

    @classmethod
    async def start(cls, tenant_id: str, caller_number: str = "", http=None, llm=None, settings=None):
        call = await prepare_call(tenant_id, "text", caller_number, http=http)
        return cls(call, llm or make_llm(settings), settings)

    @property
    def ended(self) -> bool:
        return self.call.state.ended or self.call.state.transfer_to is not None

    def transcript(self) -> list[dict]:
        return [{"role": m["role"], "text": m["content"].split("\n[triage hint")[0]} for m in self.messages
                if m["role"] in ("user", "assistant") and m.get("content")]

    async def say(self, user_text: str) -> str:
        content = user_text
        hit = self.call.pack.triage_text(user_text)
        if hit and hit[0] != "routine":
            content += "\n" + triage_hint(*hit)
        self.messages.append({"role": "user", "content": content})

        reply_parts: list[str] = []
        for _ in range(self.settings.llm_max_tool_rounds):
            t0 = time.perf_counter()
            resp = await self.llm.chat.completions.create(
                model=self.settings.llm_model, messages=self.messages, tools=self.call.tool_specs,
                temperature=self.settings.llm_temperature, extra_body=self.settings.llm_extra_body or None,
            )
            self.latencies_ms.append(int((time.perf_counter() - t0) * 1000))
            msg = resp.choices[0].message
            text = THINK_RE.sub("", msg.content or "").strip()
            if text:
                reply_parts.append(text)
            if not msg.tool_calls:
                self.messages.append({"role": "assistant", "content": text})
                break
            self.messages.append({
                "role": "assistant", "content": text or None,
                "tool_calls": [{"id": tc.id, "type": "function",
                                "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                               for tc in msg.tool_calls],
            })
            for tc in msg.tool_calls:
                result = await self.call.tools.execute(tc.function.name, tc.function.arguments)
                self.messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result)})
            if self.call.state.ended:  # end_call: the goodbye was already said
                break
        return " ".join(reply_parts)

    async def close(self):
        await self.call.finish(self.transcript())
