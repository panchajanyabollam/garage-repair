"""Missed-call reconciliation (BUILD_SPEC 9.5).

When our API is down, calls land on the tenant's fallback agent and Retell's webhooks to us fail. Once we
recover, this job lists Retell calls in a time window, finds the ones we have no record of, and stores them
(with transcript) through the normal call path: `call.completed` then drives summary + owner notification.
Every reconciled call is logged as a warning so it shows up in alerts.

Runs from the `reconciler` worker (message `{"since_ms", "until_ms"}`), a schedule (phase 8), or
`python -m app.cli retell-reconcile --minutes 120`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from app.channels.voice.retell.llm_ws import VoiceDeps
from app.core.db.session import tenant_session
from app.core.services import telephony
from app.observability.logging import get_logger

log = get_logger(__name__)

PAGE = 200


@dataclass
class ReconcileResult:
    seen: int = 0
    reconciled: list[str] = field(default_factory=list)
    unknown_number: list[str] = field(default_factory=list)


async def list_window(deps: VoiceDeps, since_ms: int, until_ms: int) -> list[dict[str, Any]]:
    body: dict[str, Any] = {
        "filter_criteria": {
            "direction": {"type": "enum", "op": "in", "value": ["inbound"]},
            "call_status": {"type": "enum", "op": "in", "value": ["ended", "error"]},
            "start_timestamp": {"type": "range", "op": "bt", "value": [since_ms, until_ms]},
        },
        "sort_order": "ascending",
        "limit": PAGE,
    }
    items: list[dict[str, Any]] = []
    while True:
        page = await deps.retell.list_calls(body)
        items += page.get("items") or []
        if not page.get("has_more") or not page.get("pagination_key"):
            return items
        body = {**body, "pagination_key": page["pagination_key"]}


async def reconcile(deps: VoiceDeps, since_ms: int, until_ms: int) -> ReconcileResult:
    out = ReconcileResult()
    calls = await list_window(deps, since_ms, until_ms)
    out.seen = len(calls)
    by_tenant: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for c in calls:
        route = (
            await telephony.resolve_number(c.get("to_number") or "", deps.engine)
            if c.get("to_number")
            else None
        )
        if route is None:
            out.unknown_number.append(c["call_id"])
            continue
        by_tenant.setdefault(route.tenant_id, []).append(c)
    for tid, items in by_tenant.items():
        async with tenant_session(tid, deps.engine) as db:
            known = await telephony.known_call_ids(db, [c["call_id"] for c in items])
        for c in items:
            if c["call_id"] in known:
                continue
            full = await deps.retell.get_call(c["call_id"])  # list-calls omits the transcript
            async with tenant_session(tid, deps.engine) as db:
                await telephony.record_reconciled_call(db, tid, {**c, **full}, deps.now())
            out.reconciled.append(c["call_id"])
            log.warning("voice.reconciled_call", tenant_id=str(tid), call_id=c["call_id"])
    return out
