"""Retell Custom LLM WebSocket adapter.

Retell handles telephony, STT, TTS, and interruptions.
This endpoint is the conversation brain: it runs our LLM + tool loop and
sends text back to Retell using the Custom LLM protocol.

Protocol (https://docs.retellai.com/integrate-llm/setup-websocket-server):
  Retell -> us:  call_details | ping_pong | update_only |
                 response_required | reminder_required
  Us -> Retell:  config | ping_pong | response (content chunk(s), content_complete:True)

Flow for each call:
  1. Connect: send config requesting call_details.
  2. call_details: resolve tenant from to_number, run prepare_call(), cache greeting.
  3. First response_required (empty transcript): send greeting so agent speaks first.
  4. Subsequent response_required: sync new user transcript entries, run LLM+tool loop,
     stream reply back as response events.
  5. transfer_to_oncall tool: set transfer_number on the final response event.
  6. end_call tool: set end_call:True on the final response event.
  7. WebSocket close: write outcome/transcript to call log via call.finish().
"""
from __future__ import annotations

import json

import httpx
from fastapi import FastAPI, WebSocket
from loguru import logger
from openai import AsyncOpenAI

from ..agent.core_client import make_http
from ..agent.prompt import triage_hint
from ..agent.session import THINK_RE, make_llm, prepare_call
from ..config import Settings, get_settings
from ..core.api import create_app as create_core_app


async def _llm_turn(
    response_id: int,
    call,
    messages: list[dict],
    llm: AsyncOpenAI,
    settings: Settings,
) -> list[dict]:
    """Run the LLM + tool loop for one Retell response cycle.

    Returns a list of response dicts to send back (content chunks + final
    content_complete:True message, possibly with end_call or transfer_number).
    """
    out: list[dict] = []

    for _ in range(settings.llm_max_tool_rounds):
        resp = await llm.chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            tools=call.tool_specs,
            temperature=settings.llm_temperature,
            extra_body=settings.llm_extra_body or None,
        )
        msg = resp.choices[0].message
        clean_text = THINK_RE.sub("", msg.content or "").strip()
        tc_list = msg.tool_calls or []

        if not tc_list:
            # Final text response – send as a content chunk then close with content_complete
            if clean_text:
                out.append({
                    "response_type": "response",
                    "response_id": response_id,
                    "content": clean_text,
                    "content_complete": False,
                })
            final: dict = {
                "response_type": "response",
                "response_id": response_id,
                "content": "",
                "content_complete": True,
            }
            if call.state.ended:
                final["end_call"] = True
            if call.state.transfer_to:
                final["transfer_number"] = call.state.transfer_to
                logger.info(f"[retell] transfer to {call.state.transfer_to} on response_id={response_id}")
            out.append(final)
            messages.append({"role": "assistant", "content": clean_text})
            return out

        # Tool calls: append to history, execute, then loop for the agent's verbal reply
        formatted = [
            {
                "id": tc.id, "type": "function",
                "function": {"name": tc.function.name, "arguments": tc.function.arguments},
            }
            for tc in tc_list
        ]
        messages.append({
            "role": "assistant",
            "content": clean_text or None,
            "tool_calls": formatted,
        })
        if clean_text:
            out.append({
                "response_type": "response",
                "response_id": response_id,
                "content": clean_text,
                "content_complete": False,
            })

        for tc in tc_list:
            result = await call.tools.execute(tc.function.name, tc.function.arguments)
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(result)})

        # end_call was triggered by the tool – close immediately
        if call.state.ended:
            out.append({
                "response_type": "response",
                "response_id": response_id,
                "content": "",
                "content_complete": True,
                "end_call": True,
            })
            return out
        # transfer_to_oncall was triggered – let the loop continue so the agent
        # can say "I'm connecting you now", then the transfer_number goes on the
        # final no-tool-calls response above.

    return out


class RetellSession:
    """State for one Retell Custom LLM WebSocket call.

    Separating session logic from the WebSocket transport makes it trivially
    testable: call handle_event() with dicts, inspect the returned response list.
    """

    def __init__(
        self,
        call_id: str,
        settings: Settings,
        llm: AsyncOpenAI,
        http: httpx.AsyncClient | None = None,
    ):
        self.call_id = call_id
        self.settings = settings
        self.llm = llm
        self._http = http  # injected for tests; None → auto-created per request

        self.call = None
        self.messages: list[dict] = []
        self.retell_seen: int = 0  # number of Retell transcript entries already synced

    async def _ensure_call(self, tenant_id: str = "", from_number: str = "") -> None:
        """Initialize PreparedCall if not already done (idempotent)."""
        if self.call is not None:
            return
        tid = tenant_id or self.settings.default_tenant
        self.call = await prepare_call(
            tid, "retell", from_number, self.call_id, http=self._http
        )
        self.messages = [
            {"role": "system", "content": self.call.system},
            {"role": "assistant", "content": self.call.greeting},
        ]

    async def handle_event(self, event: dict) -> list[dict]:
        """Process one Retell event. Returns response dicts to send back."""
        itype = event.get("interaction_type")
        s = self.settings

        # ── call_details ────────────────────────────────────────────────────────
        if itype == "call_details":
            data = event.get("call", {})
            to_number = data.get("to_number", "")
            from_number = data.get("from_number", "")
            # from_number / to_number are absent on web calls per Retell docs

            if self._http:
                r = await self._http.get(f"/v1/tenants/by-number/{to_number}")
            else:
                async with make_http() as _http:
                    r = await _http.get(f"/v1/tenants/by-number/{to_number}")
            tenant_id = r.json()["id"] if r.status_code == 200 else s.default_tenant
            logger.info(
                f"[retell] {self.call_id}: to={to_number!r} from={from_number!r} tenant={tenant_id}"
            )
            await self._ensure_call(tenant_id, from_number)
            return []

        # ── ping_pong ────────────────────────────────────────────────────────────
        if itype == "ping_pong":
            return [{"response_type": "ping_pong", "timestamp": event["timestamp"]}]

        # ── response_required / reminder_required ────────────────────────────────
        if itype in ("response_required", "reminder_required"):
            response_id = event["response_id"]
            transcript = event.get("transcript", [])

            # Fallback if call_details never arrived (e.g. web call with no metadata)
            await self._ensure_call()

            if not transcript:
                # Agent speaks first: reply with the greeting immediately
                return [{
                    "response_type": "response",
                    "response_id": response_id,
                    "content": self.call.greeting,
                    "content_complete": True,
                }]

            # Sync new user transcript entries into our LLM message history.
            # Agent entries are skipped because we already have them in messages
            # from previous LLM rounds (possibly with tool call metadata).
            for entry in transcript[self.retell_seen:]:
                if entry["role"] == "user":
                    user_text = entry["content"]
                    hit = self.call.pack.triage_text(user_text)
                    if hit and hit[0] != "routine":
                        user_text += "\n" + triage_hint(*hit)
                    self.messages.append({"role": "user", "content": user_text})
            self.retell_seen = len(transcript)

            return await _llm_turn(response_id, self.call, self.messages, self.llm, s)

        # ── update_only / unknown ────────────────────────────────────────────────
        # update_only just carries an intermediate transcript snapshot; no reply needed.
        return []

    def transcript(self) -> list[dict]:
        return [
            {"role": m["role"], "text": m["content"].split("\n[triage hint")[0]}
            for m in self.messages
            if m["role"] in ("user", "assistant") and m.get("content")
        ]

    async def finish(self) -> None:
        if self.call:
            await self.call.finish(self.transcript())


def create_app(llm: AsyncOpenAI | None = None) -> FastAPI:
    """Create the Retell Custom LLM FastAPI app.

    Pass llm= in tests to inject a scripted fake LLM instead of the real model.
    """
    app = FastAPI(title="Receptionist Retell server")
    app.mount("/core", create_core_app())  # browse calls/bookings at /core/docs

    @app.websocket("/retell/llm/{call_id}")
    async def retell_llm(ws: WebSocket, call_id: str):
        await ws.accept()
        s = get_settings()
        session = RetellSession(call_id, s, llm or make_llm(s))

        # Ask Retell to send us call metadata (from/to numbers, dynamic variables, etc.)
        await ws.send_json({"response_type": "config", "config": {"call_details": True}})

        try:
            async for raw in ws.iter_text():
                event = json.loads(raw)
                for msg in await session.handle_event(event):
                    await ws.send_json(msg)
        except Exception:
            logger.exception(f"[retell] error in call {call_id}")
        finally:
            await session.finish()

    return app
