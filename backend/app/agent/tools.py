"""The agent's typed tools (BUILD_SPEC 8.2).

Every tool validates its input, then either calls the core API (`/v1/agent/*`) or answers from the tenant
context. Failures come back to the model as `{"error": ...}` so it can recover (another window, a callback)
instead of crashing. Values the model must not control (tenant, urgency, hold tokens, conversation id,
caller id) are filled in here, never taken from the model.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.agent.core_client import CoreClient, CoreError
from app.agent.llm.types import ToolCall, ToolSpec
from app.agent.session import Session
from app.agent.triage import stricter

_ADDRESS = {
    "type": "object",
    "properties": {
        "line1": {"type": "string", "description": "Street address"},
        "city": {"type": "string"},
        "postal_code": {"type": "string"},
    },
    "required": ["line1"],
}


def _obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required}


TOOL_SPECS: dict[str, ToolSpec] = {
    t.name: t
    for t in [
        ToolSpec(
            "classify_triage",
            "Record how urgent the caller's problem is, using the triage levels in your instructions.",
            _obj(
                {
                    "level": {"type": "string", "enum": ["safety", "urgent", "routine"]},
                    "reason": {"type": "string"},
                },
                ["level", "reason"],
            ),
        ),
        ToolSpec(
            "lookup_contact",
            "Look up the caller as an existing customer (name, appointments). Defaults to the caller id.",
            _obj({"phone": {"type": "string"}}, []),
        ),
        ToolSpec(
            "answer_faq",
            "Find the company's answer to a caller question (fees, warranty, brands, hours, ...).",
            _obj({"question": {"type": "string"}}, ["question"]),
        ),
        ToolSpec(
            "check_service_area",
            "Check whether an address is inside the company's service area.",
            _obj({"address": _ADDRESS}, ["address"]),
        ),
        ToolSpec(
            "check_availability",
            "Get open appointment windows. Urgency is applied automatically from triage.",
            _obj(
                {
                    "job_type": {"type": "string"},
                    "preferred_date": {
                        "type": "string",
                        "description": "YYYY-MM-DD, earliest day the caller wants",
                    },
                },
                [],
            ),
        ),
        ToolSpec(
            "create_booking",
            "Book the window the caller chose. window_start must be one returned by check_availability.",
            _obj(
                {
                    "customer_name": {"type": "string"},
                    "phone": {"type": "string", "description": "Only if different from the caller id"},
                    "email": {"type": "string"},
                    "address": _ADDRESS,
                    "problem_description": {"type": "string"},
                    "job_type": {"type": "string"},
                    "window_start": {"type": "string"},
                    "attributes": {"type": "object", "description": "Extra intake details"},
                },
                ["customer_name", "address", "problem_description", "job_type", "window_start"],
            ),
        ),
        ToolSpec(
            "schedule_callback",
            "Ask the office to call the caller back (caller prefers it, nothing fits, out of area).",
            _obj(
                {
                    "reason": {"type": "string"},
                    "customer_name": {"type": "string"},
                    "phone": {"type": "string"},
                    "preferred_time_text": {"type": "string", "description": "e.g. 'tomorrow afternoon'"},
                },
                ["reason"],
            ),
        ),
        ToolSpec(
            "take_message",
            "Leave a message for the office when the caller only wants to pass something on.",
            _obj(
                {
                    "message": {"type": "string"},
                    "customer_name": {"type": "string"},
                    "phone": {"type": "string"},
                },
                ["message"],
            ),
        ),
        ToolSpec(
            "cancel_booking",
            "Cancel the caller's upcoming appointment (find it with lookup_contact first).",
            _obj({"job_id": {"type": "string"}}, []),
        ),
        ToolSpec(
            "reschedule_booking",
            "Move the caller's appointment to a window from check_availability.",
            _obj({"job_id": {"type": "string"}, "window_start": {"type": "string"}}, ["window_start"]),
        ),
        ToolSpec(
            "transfer_to_oncall",
            "Connect the caller to the on-call technician (urgent problems that need a person now).",
            _obj({"reason": {"type": "string"}}, ["reason"]),
        ),
        ToolSpec(
            "end_call",
            "End the conversation once the caller has nothing else, with a one-line summary.",
            _obj({"summary": {"type": "string"}}, []),
        ),
    ]
}

BOOKING_TOOLS = {"check_availability", "create_booking", "reschedule_booking"}


def allowed_tools(s: Session) -> list[ToolSpec]:
    """The graph's guardrails: which tools the model may use in the current state (BUILD_SPEC 8.1)."""
    names = set(TOOL_SPECS)
    ctx = s.ctx
    after_hours_callback = (
        s.triage_level == "urgent" and not ctx["open_now"] and ctx["urgent_after_hours"] == "urgent_callback"
    )
    if not ctx["allow_booking"] or s.triage_level == "safety" or after_hours_callback:
        names -= BOOKING_TOOLS
    if not s.offered:
        names -= {"create_booking", "reschedule_booking"}
    if not s.upcoming_jobs:
        names -= {"cancel_booking", "reschedule_booking"}
    if s.triage_level == "routine":
        names.discard("transfer_to_oncall")
    return [TOOL_SPECS[n] for n in TOOL_SPECS if n in names]


class _Args(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Address(_Args):
    model_config = ConfigDict(extra="allow")
    line1: str = Field(min_length=3)
    city: str | None = None
    postal_code: str | None = None


class TriageArgs(_Args):
    level: Literal["safety", "urgent", "routine"]
    reason: str = ""


class PhoneArgs(_Args):
    phone: str | None = None


class FaqArgs(_Args):
    question: str


class AreaArgs(_Args):
    address: Address


class AvailabilityArgs(_Args):
    job_type: str | None = None
    preferred_date: date | None = None


class BookingArgs(_Args):
    customer_name: str = Field(min_length=2)
    phone: str | None = None
    email: str | None = None
    address: Address
    problem_description: str = Field(min_length=3)
    job_type: str
    window_start: datetime
    attributes: dict[str, Any] = Field(default_factory=dict)


class CallbackArgs(_Args):
    reason: str = Field(min_length=2)
    customer_name: str | None = None
    phone: str | None = None
    preferred_time_text: str | None = None


class MessageArgs(_Args):
    message: str = Field(min_length=2)
    customer_name: str | None = None
    phone: str | None = None


class JobArgs(_Args):
    job_id: str | None = None


class RescheduleArgs(_Args):
    job_id: str | None = None
    window_start: datetime


class TransferArgs(_Args):
    reason: str = ""


class EndArgs(_Args):
    summary: str = ""


ARGS: dict[str, type[_Args]] = {
    "classify_triage": TriageArgs,
    "lookup_contact": PhoneArgs,
    "answer_faq": FaqArgs,
    "check_service_area": AreaArgs,
    "check_availability": AvailabilityArgs,
    "create_booking": BookingArgs,
    "schedule_callback": CallbackArgs,
    "take_message": MessageArgs,
    "cancel_booking": JobArgs,
    "reschedule_booking": RescheduleArgs,
    "transfer_to_oncall": TransferArgs,
    "end_call": EndArgs,
}

SOURCE_BY_CHANNEL = {"voice": "call", "chat": "chat", "sms": "sms", "lead": "lead", "email": "lead"}

_STOP = {
    "do", "you", "is", "there", "a", "the", "and", "or", "on", "of", "to", "for", "your", "my", "i", "it",
    "what", "how", "can", "does", "are", "any", "we", "me", "with", "in", "que", "el", "la", "los", "las",
    "de", "y", "o", "en", "un", "una", "su", "mi", "es", "hay", "ustedes", "usted", "work",
}  # fmt: skip


def _terms(text: str) -> set[str]:
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    words = re.findall(r"[a-z0-9]+", folded)
    # crude stemming so "openers" meets "opener"
    return {w.rstrip("s") if len(w) > 4 else w for w in words if w not in _STOP and len(w) > 2}


def faq_matches(ctx: dict[str, Any], question: str, lang: str, limit: int = 2) -> list[dict[str, str]]:
    q = _terms(question)
    scored = []
    for f in ctx.get("faq") or []:
        doc = _terms(" ".join([f["key"].replace("_", " "), *f["question"].values(), *f["answer"].values()]))
        score = len(q & doc)
        if score:
            scored.append((score, f))
    scored.sort(key=lambda x: -x[0])
    return [
        {
            "question": f["question"].get(lang, f["question"]["en"]),
            "answer": f["answer"].get(lang, f["answer"]["en"]),
        }
        for _, f in scored[:limit]
    ]


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _match_window(s: Session, start: datetime) -> tuple[str, str | None] | None:
    for key, token in s.offered.items():
        if datetime.fromisoformat(key) == start:
            return key, token
    return None


class ToolExecutor:
    def __init__(self, core: CoreClient, session: Session) -> None:
        self.core = core
        self.s = session

    async def run(self, call: ToolCall) -> tuple[dict[str, Any], bool]:
        """(result for the model, is_error). Never raises for tool-level problems."""
        model = ARGS.get(call.name)
        if model is None or call.name not in {t.name for t in allowed_tools(self.s)}:
            return {"error": f"tool {call.name!r} is not available right now"}, True
        try:
            args = model.model_validate(call.args)
        except ValidationError as exc:
            problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:4])
            return {"error": f"invalid arguments: {problems}"}, True
        try:
            result = await getattr(self, f"_{call.name}")(args, call)
        except CoreError as exc:
            result = {"error": exc.message or exc.code, "code": exc.code}
        is_error = "error" in result
        self.s.actions.append(
            {"tool": call.name, "ok": not is_error, "args": call.args, "result": _brief(result)}
        )
        return result, is_error

    # --- tools ---

    async def _classify_triage(self, a: TriageArgs, _: ToolCall) -> dict[str, Any]:
        # The stricter of keyword net and model wins (BUILD_SPEC 8.3).
        level = stricter(self.s.triage_level, a.level)
        if level != self.s.triage_level or not self.s.triage_reason:
            self.s.triage_reason = a.reason
        self.s.triage_level = level
        return {"level": level}

    async def _lookup_contact(self, a: PhoneArgs, _: ToolCall) -> dict[str, Any]:
        phone = a.phone or self.s.caller_phone
        if not phone:
            return {"error": "no phone number to look up"}
        res: dict[str, Any] = await self.core.post("/lookup_contact", {"phone": phone})
        if phone == self.s.caller_phone or not self.s.known:
            self.s.known = res
        return res

    async def _answer_faq(self, a: FaqArgs, _: ToolCall) -> dict[str, Any]:
        answers = faq_matches(self.s.ctx, a.question, self.s.lang)
        if not answers:
            return {"answers": [], "note": "no company answer on file; offer a callback from the office"}
        return {"answers": answers}

    async def _check_service_area(self, a: AreaArgs, _: ToolCall) -> dict[str, Any]:
        res: dict[str, Any] = await self.core.post(
            "/check_service_area", {"address": a.address.model_dump(exclude_none=True)}
        )
        return res

    def _booking_urgency(self) -> str:
        return "urgent" if self.s.triage_level in ("urgent", "safety") else "routine"

    async def _check_availability(self, a: AvailabilityArgs, _: ToolCall) -> dict[str, Any]:
        body: dict[str, Any] = {"urgency": self._booking_urgency(), "language": self.s.lang}
        if a.preferred_date:
            body["preferred_date"] = a.preferred_date.isoformat()
        res = await self.core.post("/check_availability", body)
        windows = res.get("windows") or []
        self.s.offered = {w["window_start"]: w.get("hold_token") for w in windows}
        return {
            "windows": [{"window_start": w["window_start"], "label": w["label"]} for w in windows],
            "note": res.get("note", ""),
        }

    async def _create_booking(self, a: BookingArgs, call: ToolCall) -> dict[str, Any]:
        match = _match_window(self.s, a.window_start)
        if match is None:
            return {
                "error": "that window was not offered; call check_availability and use one of its windows"
            }
        if a.job_type not in self.s.ctx["job_types"]:
            return {"error": f"unknown job_type; use one of {self.s.ctx['job_types']}"}
        key, token = match
        body = {
            "customer_name": a.customer_name,
            "phone": a.phone or self.s.caller_phone,
            "email": a.email,
            "address": a.address.model_dump(exclude_none=True),
            "problem_description": a.problem_description,
            "job_type": a.job_type,
            "urgency": self._booking_urgency(),
            "window_start": key,
            "hold_token": token,
            "attributes": a.attributes,
            "source": SOURCE_BY_CHANNEL.get(self.s.channel, "call"),
            "conversation_id": self.s.conversation_id,
            "language": self.s.lang,
        }
        if not body["phone"]:
            return {"error": "need a phone number for the booking"}
        res: dict[str, Any] = await self.core.post(
            "/create_booking", body, idem=CoreClient.idem_key(self.s.conversation_id, "create_booking", body)
        )
        self.s.offered.pop(key, None)
        self.s.outcome = "booked"
        return res

    async def callback(
        self, reason: str, name: str | None, phone: str | None, when: str | None
    ) -> dict[str, Any]:
        body = {
            "phone": phone or self.s.caller_phone,
            "reason": reason,
            "urgency": self.s.triage_level,
            "customer_name": name,
            "preferred_time_text": when,
            "conversation_id": self.s.conversation_id,
            "language": self.s.lang,
        }
        if not body["phone"]:
            return {"error": "need a phone number for the callback"}
        res: dict[str, Any] = await self.core.post(
            "/schedule_callback", body, idem=CoreClient.idem_key(self.s.conversation_id, "callback", body)
        )
        self.s.outcome = self.s.outcome or "callback"
        return res

    async def _schedule_callback(self, a: CallbackArgs, _: ToolCall) -> dict[str, Any]:
        return await self.callback(a.reason, a.customer_name, a.phone, a.preferred_time_text)

    async def _take_message(self, a: MessageArgs, _: ToolCall) -> dict[str, Any]:
        return await self.callback(f"Message: {a.message}", a.customer_name, a.phone, None)

    def _job_id(self, given: str | None) -> str | None:
        ids = [j["job_id"] for j in self.s.upcoming_jobs]
        if given:
            return given if given in ids else None  # only the caller's own appointments
        return ids[0] if len(ids) == 1 else None

    async def _cancel_booking(self, a: JobArgs, _: ToolCall) -> dict[str, Any]:
        job_id = self._job_id(a.job_id)
        if job_id is None:
            return {"error": "which appointment? pass job_id from lookup_contact"}
        body = {"job_id": job_id}
        res: dict[str, Any] = await self.core.post(
            "/cancel_booking", body, idem=CoreClient.idem_key(self.s.conversation_id, "cancel", body)
        )
        self.s.outcome = "cancelled"
        return res

    async def _reschedule_booking(self, a: RescheduleArgs, _: ToolCall) -> dict[str, Any]:
        job_id = self._job_id(a.job_id)
        if job_id is None:
            return {"error": "which appointment? pass job_id from lookup_contact"}
        match = _match_window(self.s, a.window_start)
        if match is None:
            return {"error": "that window was not offered; call check_availability first"}
        key, token = match
        body = {"job_id": job_id, "window_start": key, "hold_token": token}
        res: dict[str, Any] = await self.core.post(
            "/reschedule_booking", body, idem=CoreClient.idem_key(self.s.conversation_id, "reschedule", body)
        )
        self.s.offered.pop(key, None)
        self.s.outcome = "rescheduled"
        return res

    async def _transfer_to_oncall(self, a: TransferArgs, _: ToolCall) -> dict[str, Any]:
        return await self.transfer(a.reason or self.s.triage_reason)

    async def transfer(self, reason: str) -> dict[str, Any]:
        """Live transfer on voice; on text channels, page on-call via an urgent callback (no live leg)."""
        ring = (await self.core.get("/oncall")).get("ring_list") or []
        if not ring:
            self.s.transfer = {"status": "no_one_on_call", "reason": reason}
            return {"status": "no_one_on_call"}
        if self.s.channel == "voice":
            self.s.transfer = {
                "status": "transferring",
                "reason": reason,
                "numbers": [r["phone"] for r in ring],
                "names": [r["name"] for r in ring],
            }
            self.s.outcome = "transferred"
            return {"status": "transferring", "to": ring[0]["name"]}
        cb = await self.callback(f"URGENT ({self.s.triage_level}): {reason}", None, None, "now")
        self.s.transfer = {"status": "oncall_paged", "reason": reason}
        self.s.outcome = "transferred"
        return {**cb, "status": "oncall_paged", "callback_status": cb.get("status")}

    async def _end_call(self, a: EndArgs, _: ToolCall) -> dict[str, Any]:
        self.s.ended = True
        self.s.outcome = self.s.outcome or "ended"
        return {"ok": True, "summary": a.summary}


def _brief(result: dict[str, Any]) -> dict[str, Any]:
    """What we keep in session actions: small, no hold tokens."""
    return {k: v for k, v in result.items() if k not in ("hold_token",)}
