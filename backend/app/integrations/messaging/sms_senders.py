"""SMS senders.

- Staff alerts (`STAFF_SMS_PROVIDER`): AWS End User Messaging SMS (`pinpoint-sms-voice-v2`
  SendTextMessage from one platform toll-free number), Retell outbound SMS, or none.
- Customer texts: Retell `create-sms-chat` from the tenant's Retell number (needs the number's SMS chat
  agent and A2P approval; the message is passed as a dynamic variable to an "AI speaks first" agent).
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.integrations.messaging.base import MessagingError, NotConfigured, Sms
from app.integrations.telephony.retell_api import RetellAPI, RetellAPIError


class AwsSms:
    name = "aws"

    def __init__(self, origination: str | None, region: str, endpoint_url: str | None = None) -> None:
        self._origination = origination
        self._region = region
        self._endpoint = endpoint_url
        self._client: Any = None

    def _send(self, msg: Sms) -> str:
        if not self._origination:
            raise NotConfigured("AWS_SMS_ORIGINATION_NUMBER is not set")
        if self._client is None:
            import boto3

            self._client = boto3.client(
                "pinpoint-sms-voice-v2", region_name=self._region, endpoint_url=self._endpoint
            )
        out = self._client.send_text_message(
            DestinationPhoneNumber=msg.to,
            OriginationIdentity=self._origination,
            MessageBody=msg.body,
            MessageType="TRANSACTIONAL",
        )
        return str(out["MessageId"])

    async def send(self, msg: Sms) -> str:
        try:
            return await asyncio.to_thread(self._send, msg)
        except NotConfigured:
            raise
        except Exception as exc:
            raise MessagingError(f"aws sms: {type(exc).__name__}") from exc


class RetellSms:
    """Outbound SMS through Retell. `agent_id`: an SMS chat agent that sends `{{message}}` first."""

    name = "retell"

    def __init__(self, api: RetellAPI, agent_id: str | None = None) -> None:
        self._api = api
        self._agent_id = agent_id

    async def send(self, msg: Sms) -> str:
        if not msg.from_number:
            raise NotConfigured("no Retell number with SMS for this tenant")
        body: dict[str, Any] = {
            "from_number": msg.from_number,
            "to_number": msg.to,
            "retell_llm_dynamic_variables": {"message": msg.body},
            "metadata": msg.metadata,
        }
        if self._agent_id:
            body["override_agent_id"] = self._agent_id
        try:
            out = await self._api.create_sms_chat(body)
        except RetellAPIError as exc:
            raise MessagingError(str(exc)) from exc
        return str(out["chat_id"])


class NoSms:
    name = "none"

    async def send(self, msg: Sms) -> str:
        raise NotConfigured("SMS disabled (STAFF_SMS_PROVIDER=none)")
