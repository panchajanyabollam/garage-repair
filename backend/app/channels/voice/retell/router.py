"""HTTP + WebSocket endpoints for Retell (BUILD_SPEC 9.3, 9.7). Thin: parsing, signatures, wiring.

- `POST /v1/voice/retell/inbound`  call_inbound webhook (signed)
- `WS   /v1/voice/retell/llm/{call_id}`  Custom LLM protocol
- `POST /v1/voice/retell/events`  lifecycle webhooks (signed)
- `POST /v1/voice/web-call`  "Talk to your AI": a browser call to the tenant's agent (dashboard, phase 6)
- `POST /v1/voice/verify-phone`  call a staff number and read a one-time code (phone verification)
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.core_client import CoreClient
from app.agent.factory import build_router
from app.agent.runtime import AgentRuntime, MemorySessionStore, RedisSessionStore, SessionStore
from app.channels.voice.retell import protocol as p
from app.channels.voice.retell.events_webhook import handle_event
from app.channels.voice.retell.inbound_webhook import handle_inbound
from app.channels.voice.retell.llm_ws import VERIFY_PURPOSE, RetellLLMSession, VoiceDeps
from app.channels.voice.retell.signature import verify
from app.core.auth.principal import STAFF, Principal, require_roles
from app.core.auth.tenant_context import require_tenant
from app.core.db.session import tenant_session
from app.core.services import telephony, verification
from app.core.services import tenants as tenant_svc
from app.integrations.telephony.retell_api import HttpRetellAPI, RetellAPI, RetellAPIError
from app.observability.logging import get_logger
from app.settings import Settings

log = get_logger(__name__)

router = APIRouter(tags=["voice"])


def build_voice_deps(
    settings: Settings, engine: AsyncEngine | None = None, clock: Callable[[], datetime] | None = None
) -> VoiceDeps:
    """Voice wiring for the API process and the voice workers (fakes when USE_FAKES)."""
    retell: RetellAPI
    store: SessionStore
    if settings.USE_FAKES:
        from app.integrations.fakes.retell import FakeRetellAPI

        retell, store = FakeRetellAPI(), MemorySessionStore()
    else:
        if settings.RETELL_API_KEY is None:
            raise RuntimeError("RETELL_API_KEY is required when USE_FAKES=false")
        retell = HttpRetellAPI(settings.RETELL_API_KEY.get_secret_value())
        store = RedisSessionStore(settings.REDIS_URL)
    runtime = AgentRuntime(settings, build_router(settings), lambda t: CoreClient(settings, t), store)
    return VoiceDeps(
        settings=settings,
        runtime=runtime,
        retell=retell,
        engine=engine,
        clock=clock,
    )


def voice_deps(app: FastAPI) -> VoiceDeps:
    deps: VoiceDeps | None = getattr(app.state, "voice", None)
    if deps is None:
        deps = build_voice_deps(
            app.state.settings, getattr(app.state, "db_engine", None), getattr(app.state, "clock", None)
        )
        app.state.voice = deps
    return deps


async def _signed_body(request: Request, deps: VoiceDeps) -> bytes:
    raw = await request.body()
    key = deps.settings.RETELL_API_KEY.get_secret_value() if deps.settings.RETELL_API_KEY else ""
    if not verify(raw, key, request.headers.get("x-retell-signature")):
        log.warning("voice.bad_signature", path=request.url.path)
        raise HTTPException(401, "invalid signature")
    return raw


@router.post("/v1/voice/retell/inbound", include_in_schema=False)
async def inbound(request: Request) -> JSONResponse:
    deps = voice_deps(request.app)
    raw = await _signed_body(request, deps)
    try:
        body = p.InboundWebhook.model_validate_json(raw)
    except ValidationError:
        # Not a call (e.g. chat_inbound, handled by the SMS channel): no override.
        return JSONResponse({})
    out = await handle_inbound(deps, body)
    return JSONResponse(out.model_dump(exclude_none=True))


@router.post("/v1/voice/retell/events", status_code=204, include_in_schema=False)
async def events(request: Request) -> Response:
    deps = voice_deps(request.app)
    raw = await _signed_body(request, deps)
    try:
        ev = p.CallEvent.model_validate_json(raw)
    except ValidationError:
        log.info("voice.event_ignored")
        return Response(status_code=204)
    await handle_event(deps, ev)
    return Response(status_code=204)


@router.websocket("/v1/voice/retell/llm/{call_id}")
async def llm_socket(ws: WebSocket, call_id: str) -> None:
    deps = voice_deps(ws.app)
    await ws.accept()
    session = RetellLLMSession(deps, call_id, ws.send_text)
    await session.open()
    try:
        while True:
            await session.receive(await ws.receive_text())
    except WebSocketDisconnect:
        pass
    finally:
        await session.close()


@router.post("/v1/voice/web-call", status_code=201, tags=["voice"])
async def web_call(request: Request) -> dict[str, Any]:
    """Start a browser call with the tenant's voice agent ("Talk to your AI", BUILD_SPEC 9.7)."""
    tenant_id = require_tenant(request)
    deps = voice_deps(request.app)
    async with tenant_session(tenant_id, deps.engine) as db:
        agent = await telephony.voice_agent(db)
        cfg = await tenant_svc.get_effective_config(db, tenant_id, None)
    if agent is None or not agent.retell_agent_id:
        raise HTTPException(409, "voice agent not provisioned yet")
    out = await deps.retell.create_web_call(
        {"agent_id": agent.retell_agent_id, "metadata": {"tenant_id": str(tenant_id), "web_call": True}}
    )
    async with tenant_session(tenant_id, deps.engine) as db:
        await telephony.register_inbound_call(
            db,
            tenant_id,
            provider_call_id=out["call_id"],
            from_e164=None,
            to_e164=None,
            config_version=cfg.config_version,
            now=deps.now(),
        )
        await telephony.save_call_metrics(db, out["call_id"], {"flags": {"web_call": True}})
    return {
        "call_id": out["call_id"],
        "access_token": out["access_token"],
        "expires_at": out.get("expires_at"),
        # v3 connection details the browser SDK (RetellWebClient.startCall) needs to join
        "transport": out.get("transport", "gateway"),
        "ice_servers": out.get("ice_servers") or [],
    }


class VerifyPhoneIn(BaseModel):
    phone: str = Field(min_length=7, max_length=30)


@router.post("/v1/voice/verify-phone", status_code=201, tags=["voice"])
async def verify_phone(
    request: Request,
    body: VerifyPhoneIn,
    who: Principal = Depends(require_roles(*STAFF, allow_service=False)),  # noqa: B008
) -> dict[str, Any]:
    """Call a staff number and read a 6-digit code; the dashboard confirms it (phone verification)."""
    tenant_id = require_tenant(request)
    deps = voice_deps(request.app)
    async with tenant_session(tenant_id, deps.engine) as db:
        agent = await telephony.voice_agent(db)
        ours = [n.e164 for n in await telephony.numbers(db) if n.status == "active"]
        if agent is None or not agent.retell_agent_id or not ours:
            raise HTTPException(409, "your AI phone number isn't set up yet")
        v, code = await verification.start(db, tenant_id, body.phone, who.user_id, deps.now())
        vid, e164, expires_at = v.id, v.e164, v.expires_at
    try:
        out = await deps.retell.create_phone_call(
            {
                "from_number": ours[0],
                "to_number": e164,
                "override_agent_id": agent.retell_agent_id,
                "metadata": {
                    "tenant_id": str(tenant_id),
                    "purpose": VERIFY_PURPOSE,
                    "verification_id": str(vid),
                    "code": code,
                },
            }
        )
    except RetellAPIError as exc:
        async with tenant_session(tenant_id, deps.engine) as db:
            verification.call_failed(await verification.get(db, vid))
        log.warning("voice.verify_call_failed", status=exc.status)
        raise HTTPException(502, "we couldn't place the verification call; check the number") from exc
    async with tenant_session(tenant_id, deps.engine) as db:
        verification.call_placed(await verification.get(db, vid), str(out.get("call_id", "")))
    log.info("voice.verify_call_placed")
    return {"id": str(vid), "phone": e164, "status": "calling", "expires_at": expires_at.isoformat()}
