"""AgentRuntime: the channel-facing API of the agent brain.

Channels (voice WS in phase 4, chat widget, SMS, leads) call `start()` once and `turn()` per caller
utterance, and consume `AgentEvent`s: text to say (sentence by sentence), a transfer request, or the end of
the conversation. The runtime records the transcript, LLM usage and the outcome through the core API.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

from app.agent.core_client import CoreClient
from app.agent.graph import Deps, GraphState, build_graph
from app.agent.llm.costs import cost_micros
from app.agent.llm.router import LLMRouter
from app.agent.llm.types import Msg, Usage
from app.agent.prompts.lines import line
from app.agent.session import Session, Turn
from app.agent.tools import ToolExecutor
from app.observability.logging import get_logger
from app.settings import Settings

log = get_logger(__name__)


@dataclass(frozen=True)
class AgentText:
    text: str


@dataclass(frozen=True)
class AgentTransfer:
    numbers: list[str]
    reason: str


@dataclass(frozen=True)
class AgentEnd:
    summary: str = ""


AgentEvent = AgentText | AgentTransfer | AgentEnd


class SessionStore(Protocol):
    async def load(self, conversation_id: str) -> Session | None: ...
    async def save(self, session: Session) -> None: ...


@dataclass
class MemorySessionStore:
    sessions: dict[str, Session] = field(default_factory=dict)

    async def load(self, conversation_id: str) -> Session | None:
        return self.sessions.get(conversation_id)

    async def save(self, session: Session) -> None:
        self.sessions[session.conversation_id] = session


class RedisSessionStore:
    """Sessions in Redis so a reconnecting Retell WebSocket can land on any API instance (BUILD_SPEC 9.5)."""

    def __init__(self, url: str, ttl_s: int = 6 * 3600) -> None:
        from redis.asyncio import Redis

        self._redis = Redis.from_url(url)
        self._ttl = ttl_s

    @staticmethod
    def _key(conversation_id: str) -> str:
        return f"agent:session:{conversation_id}"

    async def load(self, conversation_id: str) -> Session | None:
        raw = await self._redis.get(self._key(conversation_id))
        return Session.model_validate_json(raw) if raw else None

    async def save(self, session: Session) -> None:
        await self._redis.set(self._key(session.conversation_id), session.model_dump_json(), ex=self._ttl)

    async def aclose(self) -> None:
        await self._redis.aclose()


class AgentRuntime:
    def __init__(
        self,
        settings: Settings,
        router: LLMRouter,
        core_factory: Callable[[uuid.UUID], CoreClient],
        store: SessionStore | None = None,
    ) -> None:
        self.settings = settings
        self.router = router
        self.core_factory = core_factory
        self.store: SessionStore = store or MemorySessionStore()
        self.graph = build_graph()
        self._cores: dict[str, CoreClient] = {}

    def _core(self, tenant_id: str) -> CoreClient:
        if tenant_id not in self._cores:
            self._cores[tenant_id] = self.core_factory(uuid.UUID(tenant_id))
        return self._cores[tenant_id]

    async def aclose(self) -> None:
        for core in self._cores.values():
            await core.aclose()

    async def start(
        self,
        tenant_id: uuid.UUID,
        channel: str,
        caller_phone: str | None,
        conversation_id: str | None = None,
    ) -> tuple[Session, str]:
        """Open a conversation. Returns the session and the greeting to say first ("" for leads).

        `conversation_id`: the channel already opened it (voice: the inbound webhook did, per call)."""
        core = self._core(str(tenant_id))
        ctx = await core.context()
        if conversation_id is None:
            conv = await core.start_conversation(channel, caller_phone, ctx["config_version"])
            conversation_id = conv["conversation_id"]
        known = await core.post("/lookup_contact", {"phone": caller_phone}) if caller_phone else None
        lang = ctx["languages"][0]
        if known and known.get("found") and known.get("language") in ctx["languages"]:
            lang = known["language"]
        s = Session(
            conversation_id=conversation_id,
            tenant_id=str(tenant_id),
            channel=channel,
            caller_phone=caller_phone,
            lang=lang,
            ctx=ctx,
            known=known,
        )
        greeting = "" if channel == "lead" else ctx["greeting"].get(lang) or ctx["greeting"]["en"]
        if greeting:
            s.messages.append(Msg(role="assistant", content=greeting))
            await core.add_turn(s.conversation_id, "agent", greeting, {"kind": "greeting"})
        await self.store.save(s)
        return s, greeting

    async def turn(self, conversation_id: str, text: str) -> AsyncIterator[AgentEvent]:
        s = await self.store.load(conversation_id)
        if s is None:
            raise KeyError(conversation_id)
        if s.ended:
            return
        core = self._core(s.tenant_id)
        deps = Deps(
            router=self.router,
            core=core,
            max_steps=self.settings.AGENT_MAX_TOOL_STEPS,
            max_tokens=self.settings.LLM_VOICE_MAX_TOKENS,
        )
        n_actions, n_usage = len(s.actions), len(s.usage)
        state: GraphState = {"session": s, "turn": Turn(user_text=text)}
        final: dict[str, Any] = dict(state)
        async for item in self.graph.astream(
            state, {"configurable": {"deps": deps}}, stream_mode=["custom", "values"]
        ):
            mode, chunk = cast(tuple[str, Any], item)
            if mode == "custom":
                yield AgentText(chunk["text"])
            else:
                final = chunk
        s, t = final["session"], final["turn"]
        for ev in t.events:
            if ev["type"] == "transfer":
                yield AgentTransfer(numbers=ev.get("numbers", []), reason=ev.get("reason", ""))
            elif ev["type"] == "end_call":
                yield AgentEnd(ev.get("summary", ""))
        await self._record(core, s, t, s.actions[n_actions:], s.usage[n_usage:])
        await self.store.save(s)

    async def transfer_failed(self, conversation_id: str) -> str:
        """The channel could not connect the transfer (no answer, busy): urgent callback + a line to say."""
        s = await self.store.load(conversation_id)
        if s is None:
            raise KeyError(conversation_id)
        core = self._core(s.tenant_id)
        await ToolExecutor(core, s).callback(f"URGENT, transfer failed: {s.triage_reason}", None, None, "now")
        s.transfer = {**(s.transfer or {}), "status": "failed"}
        s.outcome = "urgent_callback"
        said = line("transfer_failed", s.lang)
        await core.add_turn(s.conversation_id, "agent", said, {"kind": "transfer_failed"})
        await self._close(core, s)
        await self.store.save(s)
        return said

    async def _record(
        self,
        core: CoreClient,
        s: Session,
        t: Turn,
        actions: list[dict[str, Any]],
        usage: list[dict[str, Any]],
    ) -> None:
        try:
            await core.add_turn(s.conversation_id, "caller", t.user_text, {"language": s.lang})
            meta = {
                "triage_level": s.triage_level,
                "language": s.lang,
                "actions": [{"tool": a["tool"], "ok": a["ok"]} for a in actions],
            }
            await core.add_turn(s.conversation_id, "agent", " ".join(t.said), meta)
            for u in usage:
                micros, priced = cost_micros_from(u)
                await core.record_usage(
                    {
                        "conversation_id": s.conversation_id,
                        "component": "llm",
                        "quantity": u["input_tokens"] + u["output_tokens"],
                        "unit": "tokens",
                        "cost_micros": micros,
                        "latency_ms": u["latency_ms"],
                        "meta": {**u, "priced": priced},
                    }
                )
            if s.ended:
                await self._close(core, s)
        except Exception as exc:  # recording must never break a live conversation
            log.error("agent.record_failed", error=type(exc).__name__)

    async def caller_hung_up(self, conversation_id: str) -> str | None:
        """The caller left mid-conversation. Mark it abandoned and, if they were getting help with a
        problem (offered times, or urgent/safety) and we have their number, queue a callback so the lead
        isn't lost. Returns the session outcome, or None if the conversation had already finished."""
        s = await self.store.load(conversation_id)
        if s is None or s.ended or s.outcome or s.turns == 0:
            return None
        core = self._core(s.tenant_id)
        queued = False
        if s.offered or s.triage_level in ("urgent", "safety"):
            res = await ToolExecutor(core, s).callback(
                f"Caller hung up before finishing ({s.triage_reason or 'call back to help them'})",
                None,
                None,
                None,
            )
            queued = "error" not in res
        s.outcome = "callback" if queued else "abandoned"
        s.ended = True
        await self._close(core, s)
        await self.store.save(s)
        return s.outcome

    async def _close(self, core: CoreClient, s: Session) -> None:
        await core.close_conversation(
            s.conversation_id,
            {
                "outcome": s.outcome or "ended",
                "triage_level": s.triage_level,
                "language": s.lang,
                "summary": "",
            },
        )


def cost_micros_from(u: dict[str, Any]) -> tuple[int, bool]:
    return cost_micros(Usage(**u))
