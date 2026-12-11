"""Voice workers (BUILD_SPEC 9.5): missed-call reconciliation. Provisioning lives in workers/onboarding.py."""

from __future__ import annotations

import time
from functools import lru_cache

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


@handler("reconciler")
async def reconciler(message: Message) -> None:
    """`{"since_ms", "until_ms"}` (default: the last 2 hours). Safe to repeat over overlapping windows."""
    now_ms = int(time.time() * 1000)
    since = int(message.body.get("since_ms") or now_ms - DEFAULT_WINDOW_MS)
    until = int(message.body.get("until_ms") or now_ms)
    res = await reconcile(deps(), since, until)
    log.info("voice.reconcile_done", seen=res.seen, reconciled=len(res.reconciled))
