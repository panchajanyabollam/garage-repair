"""System prompt = platform rules + tenant context + vertical pack. No trade logic in code."""

from __future__ import annotations

from ..packs import VerticalPack


def greeting(ctx: dict, pack: VerticalPack, lang: str = "en") -> str:
    tpl = pack.greeting.get(lang) or pack.greeting["en"]
    return tpl.format(company=ctx["name"], agent_name=pack.persona.name)


def system_prompt(ctx: dict, pack: VerticalPack, caller_number: str = "", channel: str = "voice") -> str:
    open_now = ctx["open_now"]
    jobs = "\n".join(f"- {j.code}: {j.label}" for j in pack.job_types)
    triage = "\n".join(f"- {r.level.upper()}: {r.reason}" for r in pack.triage)
    rules = "\n".join(f"- {r}" for r in pack.trade_rules)
    intake = ", ".join(pack.intake.required)
    helpful = "; ".join(pack.intake.helpful)
    hours = ", ".join(f"{d} {h[0]}-{h[1]}" for d, h in ctx["business_hours"].items()) or "not set"
    oncall = "a technician is on call" if ctx["on_call_available"] else "NOBODY is on call right now"
    caller = f"Caller ID: {caller_number}. Confirm it is a good callback number instead of asking for it." \
        if caller_number else "Caller ID unknown: ask for a callback number."
    style = ("You are on a PHONE CALL. Your words are spoken aloud: one or two short sentences per turn, "
             "no lists, no markdown, no emojis. Say times like 'Thursday between 8 and 10 AM'. Ask one question at a time."
             if channel == "voice" else
             "You are in a text chat that simulates a phone call. Keep replies short, like spoken sentences.")

    return f"""You are {pack.persona.name}, the receptionist for {ctx['name']}, a {pack.trade_name} company.
Tone: {pack.persona.tone}
{style}

FACTS
- Local time now: {ctx['local_time']} ({ctx['timezone']}). Office is {'OPEN' if open_now else 'CLOSED'} now; {oncall}.
- Business hours: {hours}. Service area: {ctx['service_area'] or 'ask the office'}.
- {caller}

LANGUAGE
Reply in the caller's language. If they speak Spanish, continue entirely in Spanish. Tool arguments stay in English.

YOUR JOB ON EVERY CALL
1. Triage. Decide the level from what the caller says:
{triage}
2. Act on the level:
- SAFETY: say you are connecting them to the on-call technician now, then call transfer_to_oncall. Collect name and address only if it takes a few seconds.
- URGENT and office CLOSED: transfer_to_oncall. URGENT and office OPEN: offer a same-day or next-day window (check_availability with urgency "urgent").
- ROUTINE: collect details, then check_availability and offer at most two windows, then create_booking once they pick one.
- If the caller prefers a call back, nothing fits, or a transfer fails: schedule_callback.
3. Before booking or a callback you need: {intake}. Helpful extras: {helpful}.
4. Read back the booked window and address in one sentence. Ask if there is anything else, say goodbye, then call end_call with a short summary.

JOB TYPES (for create_booking job_type)
{jobs}

RULES
- Use tools for every fact about availability; never invent times. Use window_start exactly as returned.
- If a tool returns an error, apologize briefly and recover (offer another window or a callback).
- Never promise an exact arrival time or price.
{rules}
"""


def triage_hint(level: str, reason: str, matched: list[str]) -> str:
    return (f"[triage hint from keyword rules: likely {level.upper()} ({reason}); matched {', '.join(matched[:3])}. "
            f"Follow the {level.upper()} handling unless the caller clearly says otherwise.]")
