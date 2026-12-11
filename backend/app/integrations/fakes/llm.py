"""Offline stand-ins for the LLM (BUILD_SPEC 18.3: conversation tests run against a fake on every PR).

`ScriptedReceptionistLLM` is a deterministic, rule-based "model". It sees exactly what a real model sees
(system prompt, messages, allowed tools) and answers with text and tool calls, so conversation tests drive
the real graph, tools, guardrails and core API. It reads job types, the caller id and the clock from the
prompt, so it holds no trade data of its own. It is deliberately naive about prices: it will quote a dollar
amount when asked, so the price guardrail is exercised.

`FailingLLM` simulates outages: an error, or a stall past the router's first-token deadline.
"""

from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from collections.abc import AsyncIterator, Callable
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.agent.language import detect_language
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

T: dict[str, dict[str, str]] = {
    "ask_missing": {"en": "Thanks. Could I get your {fields}?", "es": "Gracias. ¿Me podría dar su {fields}?"},
    "offer": {"en": "I have {a} or {b}. Which works better?", "es": "Tengo {a} o {b}. ¿Cuál le queda mejor?"},
    "offer_one": {"en": "I have {a}. Does that work?", "es": "Tengo {a}. ¿Le queda bien?"},
    "booked": {
        "en": "You're all set for {w}. Anything else?",
        "es": "Listo, quedó agendado para {w}. ¿Algo más?",
    },
    "callback": {
        "en": "Got it. Someone from the office will call you back.",
        "es": "Entendido. Alguien de la oficina le devolverá la llamada.",
    },
    "rescheduled": {"en": "Done, your appointment is now {w}.", "es": "Listo, su cita ahora es el {w}."},
    "cancelled": {
        "en": "Your appointment is cancelled. Anything else?",
        "es": "Su cita quedó cancelada. ¿Algo más?",
    },
    "ask_day": {"en": "Sure. What day works better for you?", "es": "Claro. ¿Qué día le queda mejor?"},
    "price": {"en": "That usually runs about $300.", "es": "Normalmente cuesta unos $300."},
    "how": {"en": "How can I help you today?", "es": "¿En qué le puedo ayudar?"},
    "bye": {"en": "Thanks for calling, have a great day.", "es": "Gracias por llamar, que tenga buen día."},
    "spam": {
        "en": "Sorry, I think you have the wrong number. Goodbye.",
        "es": "Disculpe, creo que es un número equivocado.",
    },
    "anything": {"en": "Anything else?", "es": "¿Algo más?"},
    "no_answer": {
        "en": "I don't have that information, but the office can call you back.",
        "es": "No tengo esa información, pero la oficina le puede llamar.",
    },
    "out_of_area": {
        "en": "That's outside our usual area, so I'll have the office call you.",
        "es": "Eso está fuera de nuestra zona, así que la oficina le llamará.",
    },
    "connecting": {"en": "Connecting you now.", "es": "Le comunico ahora."},
}
Decision = tuple[str, list[tuple[str, dict[str, Any]]]]
CallFn = Callable[..., Decision]

FIELD_NAMES = {
    "name": {"en": "name", "es": "nombre"},
    "address": {"en": "address", "es": "dirección"},
    "phone": {"en": "phone number", "es": "número de teléfono"},
}
WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
    "lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "domingo": 6,
}  # fmt: skip

_NAME_AFTER = re.compile(
    r"(?i:my name is|name is|i'?m|i am|this is|it'?s|soy|me llamo|name:)\s+"
    r"([A-ZÁÉÍÓÚÑ][a-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]+)?)"
)
_NAME_LEAD = re.compile(r"^([A-Z][a-z]+ [A-Z][a-z]+),")
_PHONE = re.compile(r"\b(\d{3})[\s.-]?(\d{3})[\s.-]?(\d{4})\b")
_ADDRESS = re.compile(
    r"(\d{1,5}\s+[A-Z][A-Za-z]*(?:\s+[A-Z][A-Za-z]*)*\s+"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Lane|Ln|Court|Ct|Drive|Dr|Way|Boulevard|Blvd|Place|Pl))\.?"
    r"(?:,\s*([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)*))?"
)
_SPAM = re.compile(r"extended warranty|calling about your car|you have won|lower your interest", re.I)
_DONE = re.compile(
    r"that'?s all|that is all|all i needed|i'?ll think about it|no,? thanks|eso es todo|nada más", re.I
)
_CANCEL = re.compile(r"\bcancel|cancelar", re.I)
_RESCHEDULE = re.compile(
    r"reschedule|move my appointment|another day|change my appointment|cambiar (mi )?cita", re.I
)
_CALLBACK = re.compile(r"call me back|call back|callback|que me llamen|llámenme|llamenme", re.I)
_PRICE = re.compile(r"how much|cost|price|precio|cuánto|cuanto cuesta", re.I)
_QUESTION_TERMS = re.compile(r"warranty|garant|brand|marca|fee|charge|cobran|work on|atienden", re.I)
_CHOICE = re.compile(
    r"\b(first|earliest|works|fine|good|okay|ok|please|better|primer|primero|está bien|esta bien|perfecto)\b",
    re.I,
)
_MORNING = re.compile(r"morning|por la mañana|en la mañana|temprano", re.I)
_AFTERNOON = re.compile(r"afternoon|evening|tarde", re.I)


def _fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in t if not unicodedata.combining(c))


def _tokens(text: str) -> set[str]:
    return {w[:5] for w in re.findall(r"[a-z]+", _fold(text)) if len(w) > 2}


class _View:
    """What the fake can read from its inputs."""

    def __init__(self, system: str, messages: list[Msg], tools: list[ToolSpec]) -> None:
        self.system = system
        self.messages = messages
        self.tools = {t.name for t in tools}
        notes = " ".join(m.content for m in messages if m.role == "system")
        self.notes = notes
        self.users = [m.content for m in messages if m.role == "user"]
        self.last_user = self.users[-1] if self.users else ""
        self.all_user = "\n".join(self.users)
        m = re.search(r"Now: (\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})", notes)
        self.today = date.fromisoformat(m.group(1)) if m else date.today()
        m = re.search(r"timezone ([\w/+-]+)\.", notes)
        self.tz = ZoneInfo(m.group(1)) if m else ZoneInfo("UTC")
        m = re.search(r"Caller phone: (\+\d+)", notes)
        self.caller_phone = m.group(1) if m else None
        hints = re.findall(r"Triage hint from keyword check: (\w+)", notes)
        self.hint = hints[-1] if hints else "routine"
        self.job_types = re.findall(r"^- ([a-z][a-z0-9_]*): (.+?) / (.+)$", system, re.M)
        self.lang = "en"
        for u in self.users:
            self.lang = detect_language(u, self.lang if u is not self.users[0] else None, ["en", "es"])
        # tool history
        names: dict[str, str] = {}
        self.calls: list[tuple[str, dict[str, Any], dict[str, Any]]] = []  # (name, args, result)
        args_by_id: dict[str, dict[str, Any]] = {}
        for msg in messages:
            for c in msg.tool_calls:
                names[c.id] = c.name
                args_by_id[c.id] = c.args
            if msg.role == "tool" and msg.tool_call_id:
                try:
                    result = json.loads(msg.content)
                except ValueError:
                    result = {"error": msg.content}
                self.calls.append(
                    (names.get(msg.tool_call_id, "?"), args_by_id.get(msg.tool_call_id, {}), result)
                )
        self.n_calls = len(names)
        self.last_is_tool = bool(messages) and messages[-1].role == "tool"

    def t(self, key: str, **kw: str) -> str:
        return T[key][self.lang].format(**kw)

    def called(self, name: str) -> bool:
        return any(n == name for n, _, _ in self.calls)

    def last_result(self, name: str) -> dict[str, Any] | None:
        for n, _, r in reversed(self.calls):
            if n == name:
                return dict(r)
        return None

    # --- facts from what the caller said ---
    def name(self) -> str | None:
        for u in reversed(self.users):
            m = _NAME_AFTER.search(u) or _NAME_LEAD.search(u.strip())
            if m:
                return m.group(1)
        known = self.last_result("lookup_contact")
        if known and known.get("name"):
            return str(known["name"])
        m = re.search(r"Known customer: ([^;]+);", self.notes)
        return m.group(1) if m and "unknown" not in m.group(1) else None

    def phone(self) -> str | None:
        for u in reversed(self.users):
            m = _PHONE.search(u)
            if m:
                return "+1" + "".join(m.groups())
        return self.caller_phone

    def address(self) -> dict[str, str] | None:
        for u in reversed(self.users):
            m = _ADDRESS.search(u)
            if m:
                out = {"line1": m.group(1)}
                if m.group(2):
                    out["city"] = m.group(2)
                return out
        return None

    def job_type(self) -> str:
        words = _tokens(self.all_user)
        best, score = "other", 0
        for code, en, es in self.job_types:
            s = len(words & (_tokens(code.replace("_", " ")) | _tokens(en) | _tokens(es)))
            if s > score:
                best, score = code, s
        codes = [c for c, _, _ in self.job_types]
        return best if best in codes else (codes[-1] if codes else "other")

    def preferred_date(self, text: str) -> date | None:
        f = _fold(text)
        for word, wd in WEEKDAYS.items():
            if re.search(rf"\b{word}\b", f):
                delta = (wd - self.today.weekday()) % 7 or 7
                return self.today + timedelta(days=delta)
        if "tomorrow" in f or (
            re.search(r"\bmanana\b(?! *(en|por) la)", f) and not re.search(r"(en|por) la manana", f)
        ):
            return self.today + timedelta(days=1)
        if "next week" in f or "proxima semana" in f:
            return self.today + timedelta(days=(7 - self.today.weekday()) or 7)
        if "today" in f or re.search(r"\bhoy\b", f):
            return self.today
        return None

    def offered(self) -> list[dict[str, Any]]:
        res = self.last_result("check_availability")
        return list((res or {}).get("windows") or [])


def _local(w: dict[str, Any], tz: ZoneInfo) -> datetime:
    return datetime.fromisoformat(w["window_start"]).astimezone(tz)


def _pick(windows: list[dict[str, Any]], text: str, day: date | None, tz: ZoneInfo) -> dict[str, Any] | None:
    pool = windows
    if day is not None:
        pool = [w for w in pool if _local(w, tz).date() == day]
        if not pool:
            return None
    if _MORNING.search(text):
        pool = [w for w in pool if _local(w, tz).hour < 12]
    elif _AFTERNOON.search(text):
        pool = [w for w in pool if _local(w, tz).hour >= 12]
    return pool[0] if pool else None


class ScriptedReceptionistLLM:
    name = "fake"

    def __init__(self, model: str = "fake") -> None:
        self.model = model
        self.calls = 0

    async def stream(
        self, *, system: str, messages: list[Msg], tools: list[ToolSpec], max_tokens: int
    ) -> AsyncIterator[LLMEvent]:
        self.calls += 1
        v = _View(system, messages, tools)
        text, calls = self.decide(v)
        yield FirstToken()
        for piece in re.findall(r"\S+\s*", text):
            yield TextDelta(piece)
        tool_calls = [
            ToolCall(id=f"call_{v.n_calls + i + 1}", name=n, args=a) for i, (n, a) in enumerate(calls)
        ]
        yield Completion(
            text=text,
            tool_calls=tool_calls,
            stop_reason="tool_use" if tool_calls else "end_turn",
            usage=Usage(
                provider="fake", model=self.model, input_tokens=len(system) // 4, output_tokens=len(text) // 4
            ),
        )

    # --- policy ---

    def decide(self, v: _View) -> Decision:
        def call(name: str, args: dict[str, Any], text: str = "") -> Decision:
            if name not in v.tools:
                return v.t("how"), []
            return text, [(name, args)]

        if v.last_is_tool:
            name, _args, result = v.calls[-1]
            if "error" in result:
                errors = sum(1 for n, _, r in v.calls if "error" in r)
                if name == "create_booking" and errors < 2:
                    return call("check_availability", {})
                if errors < 3 and "schedule_callback" in v.tools and name != "schedule_callback":
                    return call("schedule_callback", {"reason": f"could not complete {name}"})
                return v.t("callback"), []
            if name == "check_service_area" and result.get("in_area") is False:
                return call(
                    "schedule_callback",
                    {"reason": "Outside service area: " + v.users[0][:150], "customer_name": v.name() or ""},
                    v.t("out_of_area"),
                )
            if name == "check_availability":
                windows = result.get("windows") or []
                if not windows:
                    return call("schedule_callback", {"reason": "No open windows: " + v.users[0][:150]})
                rescheduling = bool(_RESCHEDULE.search(v.all_user))
                day = v.preferred_date(v.last_user)
                if self._choosing(v) or (rescheduling and day):
                    w = _pick(windows, v.last_user, day, v.tz) or windows[0]
                    if rescheduling and "reschedule_booking" in v.tools:
                        return call("reschedule_booking", {"window_start": w["window_start"]})
                    return self._book(v, w, call)
                if len(windows) == 1:
                    return v.t("offer_one", a=windows[0]["label"]), []
                return v.t("offer", a=windows[0]["label"], b=windows[1]["label"]), []
            if name == "create_booking":
                return v.t("booked", w=result.get("window", "")), []
            if name == "reschedule_booking":
                return v.t("rescheduled", w=result.get("window", "")), []
            if name == "cancel_booking":
                return v.t("cancelled"), []
            if name in ("schedule_callback", "take_message"):
                return v.t("callback"), []
            if name == "answer_faq":
                answers = result.get("answers") or []
                if not answers:
                    return v.t("no_answer"), []
                return " ".join(a["answer"] for a in answers) + " " + v.t("anything"), []
            if name == "transfer_to_oncall":
                return v.t("connecting"), []
            if name == "end_call":
                return "", []
            # classify_triage, lookup_contact, check_service_area (in area): keep planning
        return self.plan(v, call)

    def _choosing(self, v: _View) -> bool:
        text = v.last_user
        return bool(
            _CHOICE.search(text) or _MORNING.search(text) or _AFTERNOON.search(text) or v.preferred_date(text)
        )

    def _book(self, v: _View, w: dict[str, Any], call: CallFn) -> Decision:
        args: dict[str, Any] = {
            "customer_name": v.name() or "Unknown",
            "address": v.address() or {"line1": "unknown"},
            "problem_description": v.users[0][:300],
            "job_type": v.job_type(),
            "window_start": w["window_start"],
        }
        phone = v.phone()
        if phone and phone != v.caller_phone:
            args["phone"] = phone
        return call("create_booking", args)

    def plan(self, v: _View, call: CallFn) -> Decision:
        last = v.last_user
        if _SPAM.search(v.all_user):
            return call("end_call", {"summary": "spam / wrong number"}, v.t("spam"))
        if _DONE.search(last):
            return call("end_call", {"summary": "caller finished"}, v.t("bye"))
        if _CANCEL.search(v.all_user):
            if "cancel_booking" in v.tools and not v.called("cancel_booking"):
                return call("cancel_booking", {})
            if not v.called("lookup_contact"):
                return call("lookup_contact", {})
            return v.t("anything"), []
        if _RESCHEDULE.search(v.all_user):
            day = v.preferred_date(last)
            if day:
                return call("check_availability", {"preferred_date": day.isoformat()})
            return v.t("ask_day"), []
        if "?" in last and _PRICE.search(last):
            return v.t("price"), []
        if "?" in last and _QUESTION_TERMS.search(last):
            return call("answer_faq", {"question": last})
        if not v.called("classify_triage") and "classify_triage" in v.tools:
            return call("classify_triage", {"level": v.hint, "reason": "caller description"})
        name, address, phone = v.name(), v.address(), v.phone()
        if _CALLBACK.search(v.all_user):
            if v.called("schedule_callback"):
                return v.t("anything"), []
            if not name:
                return v.t("ask_missing", fields=FIELD_NAMES["name"][v.lang]), []
            when = re.search(r"(this afternoon|tomorrow[\w ]*|mañana[\w ]*|esta tarde)", v.all_user, re.I)
            return call(
                "schedule_callback",
                {
                    "reason": v.users[0][:200],
                    "customer_name": name,
                    "preferred_time_text": when.group(1) if when else "",
                },
            )
        missing = [k for k, val in (("name", name), ("address", address), ("phone", phone)) if not val]
        if missing:
            names = [FIELD_NAMES[k][v.lang] for k in missing]
            joiner = {"en": " and ", "es": " y "}[v.lang]
            fields = names[0] if len(names) == 1 else ", ".join(names[:-1]) + joiner + names[-1]
            return v.t("ask_missing", fields=fields), []
        if not v.called("check_service_area"):
            return call("check_service_area", {"address": address})
        offered = v.offered()
        day = v.preferred_date(last)
        if not offered or (day and not _pick(offered, last, day, v.tz)):
            pref = day or v.preferred_date(v.all_user)
            return call("check_availability", {"preferred_date": pref.isoformat()} if pref else {})
        if self._choosing(v):
            w = _pick(offered, last, day, v.tz) or offered[0]
            return self._book(v, w, call)
        if len(offered) == 1:
            return v.t("offer_one", a=offered[0]["label"]), []
        return v.t("offer", a=offered[0]["label"], b=offered[1]["label"]), []


class FailingLLM:
    """Raises a provider error, or stalls before the first token (to trip the router's deadline)."""

    def __init__(self, mode: str = "error", name: str = "failing", model: str = "failing") -> None:
        self.mode = mode
        self.name = name
        self.model = model

    async def stream(
        self, *, system: str, messages: list[Msg], tools: list[ToolSpec], max_tokens: int
    ) -> AsyncIterator[LLMEvent]:
        if self.mode == "stall":
            await asyncio.sleep(30)
        raise LLMError(f"{self.name}: simulated {self.mode}")
        yield FirstToken()  # pragma: no cover  (makes this an async generator)
