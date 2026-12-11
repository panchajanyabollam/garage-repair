"""Twilio webhook answers with a media-stream TwiML for the dialed tenant."""

import httpx
import pytest

pytest.importorskip("pipecat")


async def test_incoming_call_twiml(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/phone.db")
    monkeypatch.setenv("PUBLIC_URL", "https://example.ngrok.app")
    from receptionist.agent import core_client
    from receptionist.config import get_settings
    get_settings.cache_clear()
    core_client._inprocess_app = None
    from receptionist.core.seed import seed
    from receptionist.voice.server import create_app

    async with core_client.make_http() as http:
        await seed(http)
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://srv") as c:
        r = await c.post("/twilio/voice", data={"To": "+15550100000", "From": "+15551112222"})
    body = r.text
    assert r.headers["content-type"].startswith("application/xml")
    assert 'url="wss://example.ngrok.app/twilio/ws"' in body
    assert 'name="tenant_id" value="acme-garage"' in body
    assert 'name="caller" value="+15551112222"' in body
    get_settings.cache_clear()
    core_client._inprocess_app = None
