"""The agent graph (BUILD_SPEC 8.1): one LangGraph state machine per caller turn.

    START -> prepare -> (safety / urgent after hours) -> forced_transfer -> END
                     -> llm -> (tool calls) -> tools -> llm ... -> END
                                                   -> forced_transfer (triage raised by the model)
                                                   -> give_up (too many steps)

`prepare` runs the deterministic parts before the model sees the turn: language detection and the triage
keyword net. Emergencies never depend on the model: `forced_transfer` announces and transfers directly.
The model produces the wording and picks tools; `allowed_tools` (tools.py) limits which tools it may use in
the current state. Text streams out sentence by sentence through the guardrails.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agent.core_client import CoreClient
from app.agent.guardrails import Guardrails, SentenceGate
from app.agent.language import detect_language
from app.agent.llm.router import LLMRouter
from app.agent.llm.types import Completion, LLMUnavailable, Msg, TextDelta
from app.agent.prompts.lines import line
from app.agent.prompts.system import build_system_prompt, context_note, triage_note
from app.agent.session import Session, Turn
from app.agent.tools import ToolExecutor, allowed_tools
from app.agent.triage import keyword_triage, severity
from app.observability.logging import get_logger

log = get_logger(__name__)

LANG_NAMES = {"en": "English", "es": "Spanish"}


class GraphState(TypedDict):
    session: Session
    turn: Turn


@dataclass
class Deps:
    router: LLMRouter
    core: CoreClient
    max_steps: int = 6
    max_tokens: int = 600


def _deps(config: RunnableConfig) -> Deps:
    deps = (config.get("configurable") or {})["deps"]
    assert isinstance(deps, Deps)
    return deps


def _say(t: Turn, text: str, writer: Callable[[Any], None] | None = None) -> None:
    t.said.append(text)
    (writer or get_stream_writer())({"type": "text", "text": text})


def needs_forced_transfer(s: Session) -> bool:
    if s.transfer is not None or s.ended:
        return False
    if s.triage_level == "safety":
        return True
    return s.triage_level == "urgent" and not s.ctx["open_now"] and s.ctx["urgent_after_hours"] == "transfer"


async def prepare(state: GraphState) -> GraphState:
    s, t = state["session"], state["turn"]
    s.turns += 1
    before = s.lang
    s.lang = detect_language(t.user_text, s.lang if s.turns > 1 else None, s.ctx["languages"])
    level, reason, keyword = keyword_triage(t.user_text, s.ctx["triage"])
    s.messages.append(Msg(role="user", content=t.user_text))
    notes = []
    if s.turns == 1:
        notes.append(context_note(s.ctx, s.caller_phone, s.known))
    if severity(level) > severity(s.triage_level):
        s.triage_level, s.triage_reason = level, reason
        notes.append(triage_note(level, reason, keyword))
    if s.lang != before or (s.turns == 1 and s.lang != "en"):
        notes.append(f"The caller is speaking {LANG_NAMES.get(s.lang, s.lang)}; reply in that language.")
    if notes:
        s.messages.append(Msg(role="system", content=" ".join(notes)))
    return {"session": s, "turn": t}


def after_prepare(state: GraphState) -> Literal["forced_transfer", "llm"]:
    return "forced_transfer" if needs_forced_transfer(state["session"]) else "llm"


async def _transfer_outcome(s: Session, t: Turn, ex: ToolExecutor, result: dict[str, Any]) -> None:
    """Shared by the forced path and a model-initiated transfer."""
    status = result.get("status")
    if status == "transferring":
        t.events.append({"type": "transfer", **(s.transfer or {})})
        s.ended = True  # the call leaves the agent; a failed transfer comes back via transfer_failed()
    elif status == "oncall_paged":
        _say(t, line("oncall_paged", s.lang))
        s.ended = True
    else:  # nobody on call: urgent callback per transfer policy fallback
        await ex.callback(f"URGENT, nobody on call: {s.triage_reason}", None, None, "now")
        s.outcome = "urgent_callback"
        _say(t, line("transfer_failed", s.lang))


async def forced_transfer(state: GraphState, config: RunnableConfig) -> GraphState:
    s, t = state["session"], state["turn"]
    ex = ToolExecutor(_deps(config).core, s)
    if s.channel == "voice":
        _say(t, line("transfer_announce", s.lang))
    advice = s.ctx.get("safety_advice")
    if s.triage_level == "safety" and advice:
        _say(t, advice.get(s.lang) or advice["en"])
    result = await ex.transfer(s.triage_reason)
    s.actions.append({"tool": "transfer_to_oncall", "ok": True, "forced": True, "result": result})
    await _transfer_outcome(s, t, ex, result)
    s.messages.append(Msg(role="assistant", content=" ".join(t.said)))
    return {"session": s, "turn": t}


async def llm(state: GraphState, config: RunnableConfig) -> GraphState:
    s, t = state["session"], state["turn"]
    deps = _deps(config)
    writer = get_stream_writer()
    gate = SentenceGate(Guardrails.from_context(s.ctx, s.lang))
    completion: Completion | None = None
    t.steps += 1
    try:
        async for ev in deps.router.stream(
            system=build_system_prompt(s.ctx, s.channel),
            messages=s.messages,
            tools=allowed_tools(s),
            max_tokens=deps.max_tokens,
        ):
            if isinstance(ev, TextDelta):
                for sentence in gate.feed(ev.text):
                    _say(t, sentence, writer)
            elif isinstance(ev, Completion):
                completion = ev
        for sentence in gate.flush():
            _say(t, sentence, writer)
    except LLMUnavailable as exc:
        log.error("agent.llm_unavailable", error=str(exc))
        for sentence in gate.flush():
            _say(t, sentence, writer)
        _say(t, line("llm_down", s.lang), writer)
        ex = ToolExecutor(deps.core, s)
        await ex.callback("Agent could not answer (AI outage); call back", None, None, "now")
        s.actions.append(
            {"tool": "schedule_callback", "ok": True, "forced": True, "reason": "llm_unavailable"}
        )
        s.outcome, s.ended = "llm_unavailable", True
        t.pending = []
        return {"session": s, "turn": t}

    assert completion is not None
    msg = completion.as_message()
    if gate.guard.hits:  # history shows what the caller actually heard
        msg.content, msg.raw = gate.said, None
    s.messages.append(msg)
    s.usage.append({**completion.usage.__dict__})
    truncated = completion.stop_reason == "max_tokens"
    t.pending = [] if truncated else list(completion.tool_calls)
    return {"session": s, "turn": t}


def after_llm(state: GraphState) -> Literal["tools", "__end__"]:
    return "tools" if state["turn"].pending else "__end__"


async def tools(state: GraphState, config: RunnableConfig) -> GraphState:
    s, t = state["session"], state["turn"]
    ex = ToolExecutor(_deps(config).core, s)
    for call in t.pending:
        result, is_error = await ex.run(call)
        s.messages.append(
            Msg(role="tool", content=json.dumps(result, default=str), tool_call_id=call.id, is_error=is_error)
        )
        if call.name == "transfer_to_oncall" and not is_error:
            await _transfer_outcome(s, t, ex, result)
        if call.name == "end_call" and not is_error:
            t.events.append({"type": "end_call", "summary": result.get("summary", "")})
    t.pending = []
    return {"session": s, "turn": t}


def after_tools(
    state: GraphState, config: RunnableConfig
) -> Literal["llm", "forced_transfer", "give_up", "__end__"]:
    s, t = state["session"], state["turn"]
    if s.ended:
        return "__end__"
    if needs_forced_transfer(s):
        return "forced_transfer"
    if t.steps >= _deps(config).max_steps:
        return "give_up"
    return "llm"


async def give_up(state: GraphState, config: RunnableConfig) -> GraphState:
    s, t = state["session"], state["turn"]
    _say(t, line("too_many_steps", s.lang))
    await ToolExecutor(_deps(config).core, s).callback("Agent could not finish the request", None, None, None)
    s.messages.append(Msg(role="assistant", content=line("too_many_steps", s.lang)))
    return {"session": s, "turn": t}


def build_graph() -> CompiledStateGraph[GraphState, Any, GraphState, GraphState]:
    g = StateGraph(GraphState)
    g.add_node("prepare", prepare)
    g.add_node("forced_transfer", forced_transfer)
    g.add_node("llm", llm)
    g.add_node("tools", tools)
    g.add_node("give_up", give_up)
    g.add_edge(START, "prepare")
    g.add_conditional_edges("prepare", after_prepare)
    g.add_edge("forced_transfer", END)
    g.add_conditional_edges("llm", after_llm)
    g.add_conditional_edges("tools", after_tools)
    g.add_edge("give_up", END)
    return g.compile()
