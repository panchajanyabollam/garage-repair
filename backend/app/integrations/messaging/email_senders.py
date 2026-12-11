"""Email senders: AWS SES or Postmark (staging/prod) and SMTP (local dev → mailpit)."""

from __future__ import annotations

import asyncio
import re
import smtplib
import uuid
from email.message import EmailMessage
from typing import Any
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


class SesEmail:
    """AWS SES v2 `SendEmail` (simple content). The sender address or its domain must be verified in SES;
    until the account leaves the SES sandbox, recipients must be verified too (docs/HUMAN_TODO.md)."""

    name = "ses"

    def __init__(
        self,
        sender: str,
        region: str,
        endpoint_url: str | None = None,
        configuration_set: str | None = None,
        client: Any = None,
    ) -> None:
        self._sender, self._region, self._endpoint = sender, region, endpoint_url
        self._config_set = configuration_set
        self._client = client

    def _ses(self) -> Any:
        if self._client is None:
            import boto3

            self._client = boto3.client("sesv2", region_name=self._region, endpoint_url=self._endpoint)
        return self._client

    @staticmethod
    def _tag(value: str) -> str:
        return re.sub(r"[^A-Za-z0-9_-]", "_", value)[:256] or "_"

    def _send(self, msg: Email) -> str:
        body: dict[str, Any] = {"Text": {"Data": msg.text, "Charset": "UTF-8"}}
        if msg.html:
            body["Html"] = {"Data": msg.html, "Charset": "UTF-8"}
        params: dict[str, Any] = {
            "FromEmailAddress": self._sender,
            "Destination": {"ToAddresses": [msg.to]},
            "Content": {"Simple": {"Subject": {"Data": msg.subject, "Charset": "UTF-8"}, "Body": body}},
        }
        if msg.reply_to:
            params["ReplyToAddresses"] = [msg.reply_to]
        tags = {**msg.metadata, **({"tag": msg.tag} if msg.tag else {})}
        if tags:
            params["EmailTags"] = [{"Name": self._tag(k), "Value": self._tag(v)} for k, v in tags.items()]
        if self._config_set:
            params["ConfigurationSetName"] = self._config_set
        try:
            out = self._ses().send_email(**params)
        except Exception as exc:  # botocore ClientError and friends
            raise MessagingError(f"ses: {type(exc).__name__}: {str(exc)[:200]}") from exc
        return str(out["MessageId"])

    async def send(self, msg: Email) -> str:
        return await asyncio.to_thread(self._send, msg)
