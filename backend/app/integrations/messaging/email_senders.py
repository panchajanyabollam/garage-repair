"""Email senders: Postmark (staging/prod) and SMTP (local dev → mailpit)."""

from __future__ import annotations

import asyncio
import smtplib
import uuid
from email.message import EmailMessage
from urllib.parse import urlparse

import httpx

from app.integrations.messaging.base import Email, MessagingError

POSTMARK_URL = "https://api.postmarkapp.com/email"


class PostmarkEmail:
    name = "postmark"

    def __init__(self, token: str, sender: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._sender = sender
        self._http = httpx.AsyncClient(
            timeout=10.0,
            transport=transport,
            headers={"X-Postmark-Server-Token": token, "Accept": "application/json"},
        )

    async def send(self, msg: Email) -> str:
        body: dict[str, object] = {
            "From": self._sender,
            "To": msg.to,
            "Subject": msg.subject,
            "TextBody": msg.text,
            "MessageStream": "outbound",
        }
        if msg.html:
            body["HtmlBody"] = msg.html
        if msg.reply_to:
            body["ReplyTo"] = msg.reply_to
        if msg.tag:
            body["Tag"] = msg.tag
        if msg.metadata:
            body["Metadata"] = msg.metadata
        r = await self._http.post(POSTMARK_URL, json=body)
        data = r.json() if r.content else {}
        if r.status_code >= 400 or data.get("ErrorCode"):
            raise MessagingError(f"postmark {r.status_code}: {data.get('Message', r.text[:200])}")
        return str(data["MessageID"])


class SmtpEmail:
    """Plain SMTP without auth (mailpit). Runs the blocking client in a thread."""

    name = "smtp"

    def __init__(self, url: str, sender: str) -> None:
        u = urlparse(url)
        self._host, self._port, self._sender = u.hostname or "localhost", u.port or 25, sender

    def _send(self, msg: Email) -> str:
        m = EmailMessage()
        ref = f"<{uuid.uuid4().hex}@doordesk.local>"
        m["From"], m["To"], m["Subject"], m["Message-ID"] = self._sender, msg.to, msg.subject, ref
        if msg.reply_to:
            m["Reply-To"] = msg.reply_to
        m.set_content(msg.text)
        if msg.html:
            m.add_alternative(msg.html, subtype="html")
        with smtplib.SMTP(self._host, self._port, timeout=10) as s:
            s.send_message(m)
        return ref

    async def send(self, msg: Email) -> str:
        return await asyncio.to_thread(self._send, msg)
