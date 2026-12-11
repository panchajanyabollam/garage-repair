"""Phone server: Twilio webhook + media-stream WebSocket, plus the core API.

Twilio flow:
  1. Caller dials the tenant's Twilio number.
  2. Twilio POSTs /twilio/voice; we look up the tenant by the dialed number and
     answer with TwiML <Connect><Stream> pointing at /twilio/ws.
  3. Twilio streams 8 kHz mu-law audio over the WebSocket; Pipecat runs the call.
  4. Live transfer: we update the call over Twilio's REST API with <Dial>.
"""

from __future__ import annotations

import asyncio
from xml.sax.saxutils import escape

import httpx
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import Response
from loguru import logger

from ..agent.core_client import make_http
from ..agent.session import prepare_call
from ..config import get_settings
from ..core.api import create_app as create_core_app

TRANSFER_DELAY_S = 6  # let the agent finish "connecting you now" before Twilio takes over


def _twiml(body: str) -> Response:
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>',
                    media_type="application/xml")


async def twilio_transfer(call_sid: str, to_number: str):
    s = get_settings()
    await asyncio.sleep(TRANSFER_DELAY_S)
    if not (s.twilio_account_sid and s.twilio_auth_token):
        logger.warning(f"[transfer] no Twilio credentials; would dial {to_number}")
        return
    twiml = f"<Response><Dial>{escape(to_number)}</Dial></Response>"
    async with httpx.AsyncClient(auth=(s.twilio_account_sid, s.twilio_auth_token), timeout=10) as c:
        r = await c.post(f"https://api.twilio.com/2010-04-01/Accounts/{s.twilio_account_sid}/Calls/{call_sid}.json",
                         data={"Twiml": twiml})
        logger.info(f"[transfer] {call_sid} -> {to_number}: HTTP {r.status_code}")


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="Receptionist phone server")
    app.mount("/core", create_core_app())  # browse calls/bookings at /core/docs

    @app.post("/twilio/voice")
    async def incoming_call(request: Request):
        form = await request.form()
        to, caller = str(form.get("To", "")), str(form.get("From", ""))
        async with make_http() as http:
            r = await http.get(f"/v1/tenants/by-number/{to}")
        tenant_id = r.json()["id"] if r.status_code == 200 else s.default_tenant
        ws_url = s.public_url.replace("https://", "wss://").replace("http://", "ws://").rstrip("/") + "/twilio/ws"
        logger.info(f"incoming call to {to} from {caller} -> tenant {tenant_id}")
        return _twiml(f'<Connect><Stream url="{escape(ws_url)}">'
                      f'<Parameter name="tenant_id" value="{escape(tenant_id)}"/>'
                      f'<Parameter name="caller" value="{escape(caller)}"/>'
                      f'</Stream></Connect>')

    @app.websocket("/twilio/ws")
    async def media_stream(ws: WebSocket):
        from pipecat.runner.utils import parse_telephony_websocket
        from pipecat.serializers.twilio import TwilioFrameSerializer
        from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport

        from .pipeline import run_call

        await ws.accept()
        _, data = await parse_telephony_websocket(ws)
        custom = data.get("body", {}) or {}
        call_sid = data["call_id"]
        transport = FastAPIWebsocketTransport(ws, FastAPIWebsocketParams(
            audio_in_enabled=True, audio_out_enabled=True, add_wav_header=False,
            serializer=TwilioFrameSerializer(
                stream_sid=data["stream_id"], call_sid=call_sid,
                account_sid=s.twilio_account_sid or None, auth_token=s.twilio_auth_token or None),
        ))
        call = await prepare_call(custom.get("tenant_id", s.default_tenant), "voice",
                                  caller_number=custom.get("caller", ""), provider_call_id=call_sid)

        async def on_transfer(number: str):
            await twilio_transfer(call_sid, number)

        await run_call(transport, call, s, sample_rate=8000, on_transfer=on_transfer)

    return app
