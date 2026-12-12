"""Message templates for the notifier (English and Spanish). Trade-neutral: all trade words come from data."""

from __future__ import annotations

from typing import Any

from app.integrations.messaging.base import Email


def _es(lang: str) -> bool:
    return lang == "es"


def summary_email(brief: dict[str, Any], summary: str, to: str, dashboard_url: str) -> Email:
    es = _es(brief["lang"])
    subject = f"[{brief['company']}] {summary.split('.')[0]}"
    lines = [summary, ""]
    if brief.get("turns"):
        lines.append("Transcripción:" if es else "Transcript:")
        for t in brief["turns"][:80]:
            who = ("Cliente" if es else "Caller") if t["role"] == "caller" else "AI"
            lines.append(f"  {who}: {t['text']}")
        lines.append("")
    lines.append(
        f"{'Ver en el panel' if es else 'Open in dashboard'}: {dashboard_url}/app/calls/{brief['call_id']}"
    )
    return Email(
        to=to,
        subject=subject[:200],
        text="\n".join(lines),
        tag="call-summary",
        metadata={"call_id": brief["call_id"]},
    )


def summary_sms(brief: dict[str, Any], summary: str) -> str:
    text = f"{brief['company']}: {summary}"
    return text if len(text) <= 300 else text[:297] + "..."


def urgent_text(lang: str, company: str, who: str, phone: str | None, reason: str) -> str:
    if _es(lang):
        return f"URGENTE {company}: {who} {phone or ''} necesita una llamada YA. {reason}".strip()
    return f"URGENT {company}: call {who} {phone or ''} back NOW. {reason}".strip()


def urgent_email(lang: str, company: str, who: str, phone: str | None, reason: str, to: str) -> Email:
    body = urgent_text(lang, company, who, phone, reason)
    return Email(to=to, subject=body[:120], text=body, tag="urgent")


def booking_confirmation(lang: str, company: str, job_label: str, window: str, address: str | None) -> str:
    if _es(lang):
        where = f" en {address}" if address else ""
        return (
            f"{company}: su cita de {job_label} está confirmada para {window}{where}. "
            "Responda STOP para no recibir mensajes."
        )
    where = f" at {address}" if address else ""
    return f"{company}: your {job_label} visit is confirmed for {window}{where}. Reply STOP to opt out."


def booking_reminder(lang: str, company: str, job_label: str, window: str, hours: int) -> str:
    if _es(lang):
        when = "mañana" if hours >= 24 else "en unas horas"
        return f"{company}: recordatorio, su cita de {job_label} es {when}: {window}."
    when = "tomorrow" if hours >= 24 else "soon"
    return f"{company}: reminder, your {job_label} visit is {when}: {window}."


def customer_email(lang: str, company: str, body: str, to: str, tag: str) -> Email:
    subject = f"{company}: cita" if _es(lang) else f"{company}: your appointment"
    return Email(to=to, subject=subject, text=body, tag=tag)
