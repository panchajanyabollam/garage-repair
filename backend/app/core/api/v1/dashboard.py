"""Dashboard reads: home, call recordings, billing, live updates (SSE) (BUILD_SPEC 14)."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from app.core.api.deps import Cfg, Db, Now, TenantId
from app.core.auth.principal import AnyUserDep, Owner, Staff
from app.core.db.session import tenant_session
from app.core.models import Call
from app.core.schemas.common import CallOut
from app.core.schemas.dashboard import BillingOut, HomeOut, RecordingLink
from app.core.services import dashboard, people
from app.integrations.storage.blobs import BlobNotFound, BlobStore, build_blob_store
from app.settings import Settings

router = APIRouter(prefix="/v1", tags=["dashboard"])

LINK_TTL_S = 300  # spec 17: signed URLs, 5 minutes
RECORDING_AUD = "doordesk-recording"


def blobs(request: Request) -> BlobStore:
    store: BlobStore | None = getattr(request.app.state, "blobs", None)
    if store is None:
        store = build_blob_store(request.app.state.settings)
        request.app.state.blobs = store
    return store


@router.get("/home", response_model=HomeOut, dependencies=[Staff])
async def home(db: Db, cfg: Cfg, now: Now) -> dict[str, Any]:
    out = await dashboard.home(db, cfg.timezone, now)
    out["recent_calls"] = [CallOut.model_validate(c) for c in out["recent_calls"]]
    return out


@router.get("/calls/{call_id}/recording", response_model=RecordingLink, dependencies=[Staff])
async def recording_link(request: Request, call_id: uuid.UUID, tenant_id: TenantId, db: Db) -> dict[str, Any]:
    call = await people.get_or_404(db, Call, call_id, "call")
    if not call.recording_s3_key:
        raise HTTPException(404, "no recording for this call")
    settings: Settings = request.app.state.settings
    expires = datetime.now(UTC) + timedelta(seconds=LINK_TTL_S)
    if settings.RECORDING_URLS == "s3":
        url = await blobs(request).presign(call.recording_s3_key, LINK_TTL_S)
    else:
        token = jwt.encode(
            {
                "tid": str(tenant_id),
                "key": call.recording_s3_key,
                "exp": int(time.time()) + LINK_TTL_S,
                "aud": RECORDING_AUD,
            },
            settings.SERVICE_TOKEN_SECRET.get_secret_value(),
            algorithm="HS256",
        )
        url = f"/v1/recordings/{token}"
    return {"url": url, "expires_at": expires}


@router.get("/recordings/{token}", include_in_schema=False)
async def recording_file(request: Request, token: str) -> Response:
    """The signed link itself is the permission (an <audio> tag can't send a bearer token)."""
    settings: Settings = request.app.state.settings
    try:
        claims = jwt.decode(
            token,
            settings.SERVICE_TOKEN_SECRET.get_secret_value(),
            algorithms=["HS256"],
            audience=RECORDING_AUD,
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(403, "link expired") from exc
    key = str(claims["key"])
    if not key.startswith(f"tenants/{claims['tid']}/"):
        raise HTTPException(403, "link not valid")
    try:
        data, content_type = await blobs(request).get(key)
    except BlobNotFound as exc:
        raise HTTPException(404, "recording not found") from exc
    return Response(data, media_type=content_type, headers={"cache-control": "private, max-age=300"})


@router.get("/billing", response_model=BillingOut, dependencies=[Owner])
async def billing(tenant_id: TenantId, db: Db, cfg: Cfg, now: Now) -> dict[str, Any]:
    return await dashboard.billing(db, tenant_id, cfg.timezone, now)


@router.get(
    "/events/stream",
    dependencies=[AnyUserDep],
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def events(request: Request, tenant_id: TenantId, max_s: float = 3600.0) -> StreamingResponse:
    """Server-sent events: one `event: <type>` per new outbox event for this tenant (RLS-scoped poll every
    1.5 s), plus a heartbeat comment every 15 s. The browser refetches what changed."""
    engine = getattr(request.app.state, "db_engine", None)
    async with tenant_session(tenant_id, engine) as db:
        last = await dashboard.latest_event_id(db)

    async def stream() -> AsyncIterator[str]:
        nonlocal last
        deadline = time.monotonic() + max_s
        beat = time.monotonic()
        yield "retry: 3000\n\n"
        while time.monotonic() < deadline:
            if await request.is_disconnected():
                return
            async with tenant_session(tenant_id, engine) as db:
                rows = await dashboard.events_after(db, last)
            for ev in rows:
                last = ev.id
                data = json.dumps({"type": ev.type, **(ev.payload or {})})
                yield f"id: {ev.id}\nevent: {ev.type}\ndata: {data}\n\n"
            if time.monotonic() - beat > 15:
                beat = time.monotonic()
                yield ": ping\n\n"
            await asyncio.sleep(1.5)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
    )
