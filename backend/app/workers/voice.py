"""Voice workers (BUILD_SPEC 9.2, 9.5): Retell provisioning and missed-call reconciliation."""

from __future__ import annotations

import time
import uuid
from functools import lru_cache

from app.channels.voice.retell.agent_provisioner import provision_tenant
from app.channels.voice.retell.llm_ws import VoiceDeps
from app.channels.voice.retell.reconcile import reconcile
from app.channels.voice.retell.router import build_voice_deps
from app.observability.logging import get_logger
from app.settings import get_settings
from app.workers.queue import Message
from app.workers.runtime import handler

log = get_logger(__name__)

DEFAULT_WINDOW_MS = 2 * 3600 * 1000


@lru_cache
def deps() -> VoiceDeps:
    return build_voice_deps(get_settings())


@handler("provisioner")
async def provisioner(message: Message) -> None:
    """tenant.created / tenant.config_changed -> create or update the tenant's Retell agents and number.
    Idempotent: a second run updates in place (no second number is bought)."""
    body = message.body
    payload = body.get("payload") or body
    tenant_id = uuid.UUID(str(payload.get("tenant_id") or body["tenant_id"]))
    area_codes = [int(c) for c in payload.get("area_codes") or []]
    await provision_tenant(deps(), tenant_id, area_codes=area_codes)


@handler("reconciler")
async def reconciler(message: Message) -> None:
    """`{"since_ms", "until_ms"}` (default: the last 2 hours). Safe to repeat over overlapping windows."""
    now_ms = int(time.time() * 1000)
    since = int(message.body.get("since_ms") or now_ms - DEFAULT_WINDOW_MS)
    until = int(message.body.get("until_ms") or now_ms)
    res = await reconcile(deps(), since, until)
    log.info("voice.reconcile_done", seen=res.seen, reconciled=len(res.reconciled))
