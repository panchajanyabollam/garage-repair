"""Retell Custom LLM WebSocket (BUILD_SPEC 9.3, 9.4, 9.5): Retell does telephony, STT, TTS and turn-taking;
this handler decides what to say by running the agent runtime.

`RetellLLMSession` is transport-agnostic (`receive(frame)` in, `send(str)` out) so FakeRetell drives it in
tests; `router.py` wires it to a FastAPI WebSocket.

Rules:
- On connect send `config {auto_reconnect, call_details}`; echo every `ping_pong`.
- `call_details` → check the call is one we registered (signed inbound webhook or web-call creation), then
  start the agent and say the greeting as response 0. On a reconnect the session is resumed from the store
  and nothing is re-said.
- `response_required` / `reminder_required` → one turn at a time. A newer `response_id` makes older ones
  stale: their remaining chunks are dropped. A turn already running is allowed to finish (its tool calls must
  complete and be recorded), then only the newest request is answered.
- A transfer is the final chunk of a reply (`transfer_number`). If Retell hands the caller back (another
  `response_required` after a transfer), the next number in the ring sequence is tried; when none is left
  the agent takes an urgent callback, says so and ends the call.
- Never dead air: any internal error says a fixed line and ends the call; the events webhook then makes
  sure the owner hears about it.
"""

from __future__ import annotations

import asyncio
import contextlib
import statistics
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.prompts.lines import line
from app.agent.runtime import AgentEnd, AgentRuntime, AgentText, AgentTransfer
from app.channels.voice.retell import protocol as p
from app.core.db.session import tenant_session
from app.core.services import telephony, verification
from app.integrations.telephony.retell_api import RetellAPI
from app.observability.logging import bind_context, get_logger
from app.settings import Settings

log = get_logger(__name__)

VERIFY_PURPOSE = "verify_phone"  # outbound call that only reads a phone-verification code


def verification_script(code: str) -> str:
    spoken = ", ".join(code)
    return (
        "Hello. This is DoorDesk, checking this phone number for emergency call transfers. "
        f"Your verification code is: {spoken}. Again, your code is: {spoken}. "
        "Type it into your dashboard to finish. Goodbye."
    )


Send = Callable[[str], Awaitable[None]]


@dataclass
class VoiceDeps:
    settings: Settings
    runtime: AgentRuntime
    retell: RetellAPI
    engine: AsyncEngine | None = None  # None: the app engine
    clock: Callable[[], datetime] | None = None

    def now(self) -> datetime:
        return self.clock() if self.clock else datetime.now(UTC)


class CallRejected(Exception):
    pass


class RetellLLMSession:
    def __init__(self, deps: VoiceDeps, call_id: str, send: Send) -> None:
        self.deps = deps
        self.call_id = call_id
        self._send = send
        self.tenant_id: uuid.UUID | None = None
        self.conversation_id: str | None = None
        self.lang = "en"
        self.latest_id = -1
        self.ended = False
        self.ready = asyncio.Event()
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()
        self._consumed = ""  # caller text already answered in the current caller turn
        self.transfer: dict[str, Any] | None = None  # {"numbers": [...], "index": i, "sent": bool}
        self.latencies_ms: list[float] = []
        self.resumed = False
        self.web_call = False  # Retell can't transfer browser calls (docs: "phone calls only")

    # --- transport ------------------------------------------------------------------------------

    async def send(self, msg: p.ConfigOut | p.PingPongOut | p.ResponseOut | p.UpdateAgentOut) -> None:
        with contextlib.suppress(Exception):  # the socket may already be gone; Retell will reconnect
            await self._send(p.dump(msg))

    async def open(self) -> None:
        bind_context(call_id=self.call_id)
        await self.send(p.ConfigOut())

    async def receive(self, raw: str | bytes | dict[str, Any]) -> None:
        try:
            msg = p.parse_ws(raw)
        except ValueError:
            log.warning("voice.bad_frame")
            return
        if msg is None:
            return
        if isinstance(msg, p.PingPongIn):
            await self.send(p.PingPongOut(timestamp=msg.timestamp))
        elif isinstance(msg, p.CallDetails):
            self._spawn(self._on_call_details(msg.call))
        elif isinstance(msg, p.ResponseRequired | p.ReminderRequired):
            self.latest_id = max(self.latest_id, msg.response_id)
            self._spawn(self._respond(msg, received=time.perf_counter()))
        # update_only: Retell's live transcript; the agent keeps its own history, nothing to do.

    def _spawn(self, coro: Awaitable[None]) -> None:
        task: asyncio.Task[None] = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        """Wait for every running task (tests; and on disconnect so tool calls finish and are recorded)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def close(self) -> None:
        await self.drain()
        if self.tenant_id is None:
            return

        lat = sorted(self.latencies_ms)
        patch: dict[str, Any] = {"language": self.lang}
        if lat:
            patch["latency_p50_ms"] = int(statistics.median(lat))
            patch["latency_p95_ms"] = int(lat[min(len(lat) - 1, int(0.95 * len(lat)))])
        s = await self.deps.runtime.store.load(self.conversation_id or "")
        if s is not None:
            patch["triage_level"] = s.triage_level
            if s.outcome:
                patch["outcome"] = _call_outcome(s.outcome)
        try:
            async with tenant_session(self.tenant_id, self.deps.engine) as db:
                await telephony.save_call_metrics(db, self.call_id, patch)
        except Exception:
            log.exception("voice.metrics_failed")
        log.info("voice.ws_closed", turns=len(lat), latency_p50_ms=patch.get("latency_p50_ms"))

    # --- call setup ------------------------------------------------------------------------------

    async def _on_call_details(self, call: dict[str, Any]) -> None:
        try:
            await self._start(call)
        except CallRejected as exc:
            log.warning("voice.call_rejected", reason=str(exc))
            self.ended = True
            await self.send(
                p.ResponseOut(
                    response_id=0, content=line("voice_fault", "en"), content_complete=True, end_call=True
                )
            )
        except Exception:
            log.exception("voice.start_failed")
            self.ended = True
            await self.send(
                p.ResponseOut(
                    response_id=0, content=line("voice_fault", "en"), content_complete=True, end_call=True
                )
            )
        finally:
            self.ready.set()

    async def _start(self, call: dict[str, Any]) -> None:
        meta = call.get("metadata") or {}
        self.web_call = bool(meta.get("web_call")) or call.get("call_type") == "web_call"
        if meta.get("purpose") == VERIFY_PURPOSE:
            await self._read_verification_code(meta)
            return
        tid: uuid.UUID | None = None
        if meta.get("tenant_id"):
            with contextlib.suppress(ValueError):
                tid = uuid.UUID(str(meta["tenant_id"]))
        if tid is None and call.get("to_number"):
            route = await telephony.resolve_number(call["to_number"], self.deps.engine)
            tid = route.tenant_id if route else None
        if tid is None:
            raise CallRejected("tenant unknown")
        async with tenant_session(tid, self.deps.engine) as db:
            row = await telephony.get_call(db, self.call_id)
            if row is None or row.conversation_id is None:
                # Only calls registered by the signed inbound webhook (or our web-call endpoint) are served.
                raise CallRejected("call not registered")
            conversation_id = str(row.conversation_id)
            caller = row.from_e164 or call.get("from_number")
        self.tenant_id = tid
        self.conversation_id = conversation_id
        bind_context(tenant_id=str(tid), conversation_id=conversation_id)
        existing = await self.deps.runtime.store.load(conversation_id)
        if existing is not None:
            # Retell reconnected (ours or theirs): resume, never greet twice.
            self.resumed = True
            self.lang = existing.lang
            self.ended = existing.ended
            log.info("voice.resumed")
            return
        session, greeting = await self.deps.runtime.start(tid, "voice", caller, conversation_id)
        self.lang = session.lang
        if self.latest_id < 0:  # the caller hasn't spoken yet: greet as response 0
            await self.send(p.ResponseOut(response_id=0, content=greeting, content_complete=True))

    async def _read_verification_code(self, meta: dict[str, Any]) -> None:
        """A phone-verification call: read the code twice and hang up. Nothing else happens on it."""
        code = str(meta.get("code") or "")
        try:
            tid = uuid.UUID(str(meta.get("tenant_id")))
            vid = uuid.UUID(str(meta.get("verification_id")))
        except ValueError as exc:
            raise CallRejected("bad verification call") from exc
        async with tenant_session(tid, self.deps.engine) as db:
            ok = await verification.speakable_code(db, vid, code, self.deps.now())
        if not ok:
            raise CallRejected("verification not pending")
        self.ended = True  # tenant_id stays unset: no call record or metrics for a verification call
        log.info("voice.verify_code_read")
        await self.send(
            p.ResponseOut(
                response_id=0, content=verification_script(code), content_complete=True, end_call=True
            )
        )

    # --- turns -----------------------------------------------------------------------------------

    def _stale(self, response_id: int) -> bool:
        return response_id != self.latest_id

    async def _respond(self, msg: p.ResponseRequired | p.ReminderRequired, received: float) -> None:
        await self.ready.wait()
        async with self._lock:
            rid = msg.response_id
            if self._stale(rid):
                return
            try:
                await self._answer(msg, rid, received)
            except Exception:
                log.exception("voice.turn_failed")
                self.ended = True
                await self.send(
                    p.ResponseOut(
                        response_id=rid,
                        content=line("voice_fault", self.lang),
                        content_complete=True,
                        end_call=True,
                    )
                )

    async def _answer(self, msg: p.ResponseRequired | p.ReminderRequired, rid: int, received: float) -> None:
        # Transfers first: the agent's conversation is over once it hands off, but the call is not.
        if self.transfer and not self.transfer["sent"]:
            # The transfer was decided in a turn the caller talked over: send it now.
            await self._send_transfer(rid, received, line("transfer_announce", self.lang))
            return
        if self.transfer and self.transfer["sent"]:
            await self._transfer_returned(rid, received)
            return
        if self.ended or self.conversation_id is None:
            await self._say(rid, line("after_end", self.lang), received, end_call=True)
            return
        if isinstance(msg, p.ReminderRequired):
            await self._say(rid, line("still_there", self.lang), received)
            return
        text = self._new_caller_text(msg.transcript)
        if not text:
            await self.send(p.ResponseOut(response_id=rid, content="", content_complete=True))
            return
        await self._run_turn(rid, text, received)

    def _new_caller_text(self, transcript: list[p.Utterance]) -> str:
        """The caller's words since the agent last spoke, minus what an earlier (now stale) turn answered."""
        tail: list[str] = []
        for u in reversed(transcript):
            if u.role == "agent":
                break
            tail.append(u.content.strip())
        text = " ".join(reversed([t for t in tail if t]))
        if not tail:
            return ""
        if self._consumed and text.startswith(self._consumed):
            rest = text[len(self._consumed) :].strip()
            self._consumed = text
            return rest
        self._consumed = text
        return text

    async def _run_turn(self, rid: int, text: str, received: float) -> None:
        runtime = self.deps.runtime
        assert self.conversation_id is not None
        first = True
        finished = False
        async for ev in runtime.turn(self.conversation_id, text):
            if isinstance(ev, AgentText):
                if first:
                    self._latency(received)
                    first = False
                if not self._stale(rid):
                    await self.send(p.ResponseOut(response_id=rid, content=ev.text + " "))
            elif isinstance(ev, AgentTransfer) and ev.numbers and self.web_call:
                # No live leg on a browser call: same fallback as a transfer nobody answers.
                said = await runtime.transfer_failed(self.conversation_id)
                self.ended = True
                log.info("voice.transfer_skipped_web_call", targets=len(ev.numbers))
                if not self._stale(rid):
                    await self._say(
                        rid, f"{line('web_call_no_transfer', self.lang)} {said}", received, end_call=True
                    )
                    finished = True
                first = False
            elif isinstance(ev, AgentTransfer) and ev.numbers:
                self.transfer = {"numbers": ev.numbers, "index": 0, "sent": False, "reason": ev.reason}
                if not self._stale(rid):
                    await self._send_transfer(rid, None, "")
                    finished = True
            elif isinstance(ev, AgentEnd):
                self.ended = True
                if not self._stale(rid):
                    await self.send(
                        p.ResponseOut(response_id=rid, content="", content_complete=True, end_call=True)
                    )
                    finished = True
        s = await runtime.store.load(self.conversation_id)
        if s is not None:
            self.lang = s.lang
            if s.ended:
                self.ended = True
        if first:
            self._latency(received)
        if not finished and not self._stale(rid):
            await self.send(
                p.ResponseOut(
                    response_id=rid, content="", content_complete=True, end_call=True if self.ended else None
                )
            )

    async def _send_transfer(self, rid: int, received: float | None, say: str) -> None:
        assert self.transfer is not None and self.tenant_id is not None
        number = self.transfer["numbers"][self.transfer["index"]]
        try:
            async with tenant_session(self.tenant_id, self.deps.engine) as db:
                await telephony.request_transfer(db, self.tenant_id, self.call_id, number, self.deps.now())
        except Exception:  # recording must not block an emergency transfer
            log.exception("voice.transfer_record_failed")
        if received is not None:
            self._latency(received)
        self.transfer["sent"] = True
        log.info("voice.transfer", attempt=self.transfer["index"] + 1)
        await self.send(
            p.ResponseOut(
                response_id=rid,
                content=say,
                content_complete=True,
                no_interruption_allowed=True,
                transfer_number=number,
            )
        )

    async def _transfer_returned(self, rid: int, received: float) -> None:
        """Retell gave the caller back to us: that target didn't answer."""
        assert self.transfer is not None and self.conversation_id is not None and self.tenant_id is not None
        self.transfer["index"] += 1
        self.transfer["sent"] = False
        if self.transfer["index"] < len(self.transfer["numbers"]):
            await self._send_transfer(rid, received, line("transfer_next", self.lang))
            return
        said = await self.deps.runtime.transfer_failed(self.conversation_id)
        try:
            async with tenant_session(self.tenant_id, self.deps.engine) as db:
                await telephony.mark_transfer_failed_handled(db, self.call_id)
        except Exception:
            log.exception("voice.transfer_flag_failed")
        self.transfer = None
        self.ended = True
        await self._say(rid, said, received, end_call=True)

    async def _say(self, rid: int, text: str, received: float, *, end_call: bool = False) -> None:
        self._latency(received)
        await self.send(
            p.ResponseOut(response_id=rid, content=text, content_complete=True, end_call=end_call or None)
        )

    def _latency(self, received: float) -> None:
        self.latencies_ms.append((time.perf_counter() - received) * 1000)


def _call_outcome(outcome: str) -> str:
    """Session outcomes -> calls.outcome vocabulary (spec 5.3)."""
    return {
        "booked": "booked",
        "rescheduled": "booked",
        "callback": "callback",
        "urgent_callback": "callback",
        "transferred": "transferred",
        "answered": "info",
        "cancelled": "info",
        "abandoned": "abandoned",
    }.get(outcome, outcome[:16])
