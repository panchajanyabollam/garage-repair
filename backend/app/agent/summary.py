"""Call summaries for owners (BUILD_SPEC 11 summarizer): one short paragraph in the owner's language.

Facts (who, what was booked, when, where, urgency) are written by code from the call brief, never by the
model, so a summary can't invent an appointment. The model (LLM_ASYNC_MODEL) only adds the narrative:
what the caller needed and anything the owner should know. Without a model, or if it fails, the factual
summary alone is used, so the owner always gets a message.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.agent.llm.types import LLMClient, Msg, Usage

SENTIMENTS = ("positive", "neutral", "negative")

OUTCOME_WORDS = {
    "en": {
        "booked": "Booked",
        "callback": "Callback requested",
        "transferred": "Transferred live",
        "transfer_failed": "URGENT: transfer did not connect",
        "voicemail": "Message taken",
        "info": "Question answered",
        "ended": "Call ended",
        "spam": "Spam / wrong number",
    },
    "es": {
        "booked": "Cita agendada",
        "callback": "Pidió que le llamen",
        "transferred": "Transferida en vivo",
        "transfer_failed": "URGENTE: la transferencia no conectó",
        "voicemail": "Mensaje tomado",
        "info": "Pregunta respondida",
        "ended": "Llamada terminada",
        "spam": "Spam / número equivocado",
    },
}


@dataclass
class CallSummary:
    headline: str
    facts: list[str]
    narrative: str
    sentiment: str | None = None
    usage: list[Usage] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join([self.headline + ".", *self.facts, self.narrative]).strip()


def headline(brief: dict[str, Any]) -> str:
    lang = brief["lang"]
    words = OUTCOME_WORDS.get(lang, OUTCOME_WORDS["en"])
    who = brief.get("caller_name") or brief.get("caller_phone") or ("caller" if lang == "en" else "cliente")
    level = brief.get("triage_level")
    tag = ""
    if level in ("safety", "urgent"):
        tag = " (EMERGENCY)" if level == "safety" else " (urgent)"
        if lang == "es":
            tag = " (EMERGENCIA)" if level == "safety" else " (urgente)"
    return f"{words.get(brief['outcome'], brief['outcome'])}{tag}: {who}"


def facts(brief: dict[str, Any]) -> list[str]:
    es = brief["lang"] == "es"
    out: list[str] = []
    for j in brief.get("jobs") or []:
        when = j.get("window") or ("sin horario" if es else "no time set")
        where = f" {'en' if es else 'at'} {j['address']}" if j.get("address") else ""
        out.append(f"{j['job_type_label']}, {when}{where}.")
    for c in brief.get("callbacks") or []:
        label = "Llamar de vuelta" if es else "Call back"
        when = f" ({c['when']})" if c.get("when") else ""
        out.append(f"{label}{when}: {c['reason']}.")
    for t in brief.get("transfers") or []:
        out.append(f"{'Transferencia a' if es else 'Transfer to'} {t['to']}: {t['status']}.")
    if brief.get("caller_phone"):
        out.append(f"{'Teléfono' if es else 'Phone'}: {brief['caller_phone']}.")
    if (brief.get("flags") or {}).get("reconciled"):
        out.append(
            "Esta llamada la atendió el agente de respaldo mientras el sistema estaba caído."
            if es
            else "This call was taken by the backup agent while the system was down."
        )
    return out


SYSTEM = """You write the narrative part of a phone-call summary for the owner of a small home-service \
business. You get the call transcript and the facts already written for the owner. Write 1-2 plain \
sentences in {language}: what the caller needed and anything the owner should know (mood, special \
requests, access notes). Do not repeat the appointment time, address or phone number, and never state a \
time, price or promise that is not in the transcript. Return only JSON: \
{{"narrative": "...", "sentiment": "positive|neutral|negative"}}"""


async def summarize(brief: dict[str, Any], llm: LLMClient | None, max_tokens: int = 400) -> CallSummary:
    s = CallSummary(headline=headline(brief), facts=facts(brief), narrative="")
    turns = brief.get("turns") or []
    if llm is None or not turns:
        return s
    transcript = "\n".join(f"{t['role']}: {t['text']}" for t in turns[-60:])
    user = json.dumps(
        {"facts": s.facts, "outcome": brief["outcome"], "transcript": transcript}, ensure_ascii=False
    )
    language = "Spanish" if brief["lang"] == "es" else "English"
    try:
        completion = None
        async for ev in llm.stream(
            system=SYSTEM.format(language=language),
            messages=[Msg(role="user", content=user)],
            tools=[],
            max_tokens=max_tokens,
        ):
            completion = ev
        text = getattr(completion, "text", "") or ""
        usage = getattr(completion, "usage", None)
        if usage is not None:
            s.usage.append(usage)
        data = _json(text)
        s.narrative = str(data.get("narrative", "")).strip()[:600]
        sentiment = str(data.get("sentiment", "")).lower()
        s.sentiment = sentiment if sentiment in SENTIMENTS else None
    except Exception:  # the factual summary is enough; the narrative is a bonus
        s.narrative = ""
    return s


def _json(text: str) -> dict[str, Any]:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {}
    try:
        out = json.loads(m.group(0))
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}
