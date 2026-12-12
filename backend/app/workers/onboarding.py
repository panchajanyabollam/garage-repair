"""Provisioner worker (BUILD_SPEC 13): runs a new tenant's onboarding steps in order, recording each one.

Every step is idempotent and its outcome is stored in `provisioning_steps`:
- `done` / `skipped` steps are never run again (resumable after a crash or a retry);
- `waiting` steps depend on something outside our control (payment, a test call, A2P approval) and are
  re-checked on every run;
- a step that raises is `failed` with its error; the run stops there. The message is redelivered (retry)
  until the step has failed MAX_ATTEMPTS times; after that it waits for a manual retry from the wizard or
  admin (`POST /v1/onboarding/provisioning/retry`).

Runs on tenant.created, tenant.provisioning_requested, tenant.billing_changed and call.completed (first
test call). For live tenants, tenant.config_changed only re-syncs the Retell agents (no number purchase).
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from typing import Any

from app.channels.voice.retell.agent_provisioner import provision_tenant
from app.channels.voice.retell.llm_ws import VoiceDeps
from app.core.db.session import tenant_session
from app.core.events.outbox import emit
from app.core.events.types import EventType
from app.core.models import Tenant
from app.core.services import billing
from app.core.services import onboarding as svc
from app.core.services.telephony import resolve_number
from app.integrations.messaging.base import Email, EmailSender
from app.observability.logging import get_logger
from app.workers.queue import Message
from app.workers.runtime import handler

log = get_logger(__name__)

MAX_ATTEMPTS = 3


@dataclass
class Outcome:
    status: str  # done|waiting|skipped
    note: str | None = None
    result: dict[str, Any] = field(default_factory=dict)


@dataclass
class ProvisionDeps:
    voice: VoiceDeps
    email: EmailSender

    @property
    def settings(self) -> Any:
        return self.voice.settings

    def now(self) -> datetime:
        return self.voice.now()


class StepFailed(Exception):
    pass


StepFn = Callable[[ProvisionDeps, uuid.UUID], Awaitable[Outcome]]


async def _tenant(d: ProvisionDeps, tid: uuid.UUID) -> Tenant:
    async with tenant_session(tid, d.voice.engine) as db:
        tenant = await db.get(Tenant, tid)
        if tenant is None:
            raise StepFailed("tenant not found")
        db.expunge(tenant)
        return tenant


async def step_account(d: ProvisionDeps, tid: uuid.UUID) -> Outcome:
    await _tenant(d, tid)
    return Outcome("done")


async def step_voice_agents(d: ProvisionDeps, tid: uuid.UUID) -> Outcome:
    res = await provision_tenant(d.voice, tid, buy_number=False)
    return Outcome(
        "done", result={"voice_agent_id": res.voice_agent_id, "fallback_agent_id": res.fallback_agent_id}
    )


def can_buy_numbers(settings: Any) -> bool:
    return bool(settings.USE_FAKES or settings.RETELL_BUY_NUMBERS)


async def unassigned_number(d: ProvisionDeps) -> str | None:
    """A number on the Retell account that no agent answers and no company has claimed."""
    for item in await d.voice.retell.list_phone_numbers():
        e164 = item.get("phone_number")
        if not e164 or item.get("inbound_agents") or item.get("inbound_agent_id"):
            continue
        if await resolve_number(str(e164), d.voice.engine) is None:
            return str(e164)
    return None


async def step_phone_number(d: ProvisionDeps, tid: uuid.UUID) -> Outcome:
    async with tenant_session(tid, d.voice.engine) as db:
        number = await svc.active_number(db)
    if number is not None:
        return Outcome("done", result={"e164": number.e164})
    tenant = await _tenant(d, tid)
    if tenant.billing_status not in billing.GOOD_STANDING:
        return Outcome("waiting", "We set up your number once your plan is chosen.")
    if not can_buy_numbers(d.settings):
        return Outcome("waiting", "Number purchase is turned off on this server (RETELL_BUY_NUMBERS).")
    if d.settings.RETELL_ADOPT_UNASSIGNED_NUMBERS:
        spare = await unassigned_number(d)
        if spare:
            res = await provision_tenant(d.voice, tid, adopt_number=spare, buy_number=False)
            return Outcome("done", result={"e164": res.numbers[0] if res.numbers else None, "adopted": True})
    cap = int(d.settings.RETELL_MAX_NUMBERS or 0)
    if cap and await d.voice.retell.count_phone_numbers() >= cap:
        return Outcome("waiting", "This server has reached its phone number limit (RETELL_MAX_NUMBERS).")
    codes = [int(c) for c in (tenant.onboarding or {}).get("area_codes") or []]
    res = await provision_tenant(d.voice, tid, area_codes=codes, buy_number=True)
    return Outcome("done", result={"e164": res.numbers[0] if res.numbers else None})


async def step_sms(d: ProvisionDeps, tid: uuid.UUID) -> Outcome:
    """Customer texts go through Retell once the number's A2P 10DLC campaign is approved. Registration is
    started in Retell's console for now (docs/HUMAN_TODO.md); calls work meanwhile."""
    async with tenant_session(tid, d.voice.engine) as db:
        number = await svc.active_number(db)
        if number is None:
            return Outcome("waiting", "Needs your phone number first.")
        if number.a2p_status == "approved":
            return Outcome("done")
        if number.a2p_status is None:
            number.a2p_status = "pending"
    return Outcome("waiting", "Text-message registration (A2P) is pending. Calls work in the meantime.")


async def step_widget(d: ProvisionDeps, tid: uuid.UUID) -> Outcome:
    async with tenant_session(tid, d.voice.engine) as db:
        tenant = await db.get(Tenant, tid)
        assert tenant is not None
        ob = dict(tenant.onboarding or {})
        key = ob.get("widget_key") or f"wk_{secrets.token_urlsafe(18)}"
        tenant.onboarding = {**ob, "widget_key": key}
    api = d.settings.PUBLIC_API_URL.rstrip("/")
    return Outcome("done", result={"widget_key": key, "lead_webhook_url": f"{api}/v1/leads/{key}"})


async def step_welcome_email(d: ProvisionDeps, tid: uuid.UUID) -> Outcome:
    async with tenant_session(tid, d.voice.engine) as db:
        tenant = await db.get(Tenant, tid)
        assert tenant is not None
        owners = await svc.owner_emails(db)
        company = tenant.name
    web = d.settings.PUBLIC_WEB_URL.rstrip("/")
    product = d.settings.PRODUCT_NAME
    for name, email in owners:
        await d.email.send(
            Email(
                to=email,
                subject=f"Welcome to {product}, {company}",
                text=(
                    f"Hi {name},\n\nYour AI receptionist for {company} is being set up. Finish the steps and "
                    f"make a test call here: {web}/signup\n\nOnce your test call goes through, {product} "
                    f"answers every call, books jobs and texts you the details.\n\n- The {product} team"
                ),
                tag="welcome",
                metadata={"tenant_id": str(tid)},
            )
        )
    return Outcome("done", result={"sent": len(owners)})


async def step_test_call(d: ProvisionDeps, tid: uuid.UUID) -> Outcome:
    async with tenant_session(tid, d.voice.engine) as db:
        if await svc.has_test_call(db):
            return Outcome("done")
    return Outcome("waiting", "Call your DoorDesk number (or use 'Talk to your AI') to finish.")


async def step_go_live(d: ProvisionDeps, tid: uuid.UUID) -> Outcome:
    async with tenant_session(tid, d.voice.engine) as db:
        tenant = await db.get(Tenant, tid)
        assert tenant is not None
        if tenant.status == "live":
            return Outcome("done")
        rows = {r.step: r for r in await svc.steps(db)}
        blocking = [k for k, _, b in svc.STEPS if b and k != "go_live"]
        missing = [k for k in blocking if rows.get(k) is None or rows[k].status not in svc.FINAL]
        if tenant.billing_status not in billing.GOOD_STANDING:
            missing.append("plan")
        if missing:
            return Outcome("waiting", "Waiting for: " + ", ".join(m.replace("_", " ") for m in missing))
        if tenant.status != "onboarding":
            return Outcome("waiting", f"Company is {tenant.status}.")
        tenant.status = "live"
        tenant.live_at = d.now()
        await emit(db, tid, EventType.TENANT_LIVE, {"tenant_id": str(tid)})
    log.info("onboarding.live", tenant_id=str(tid))
    return Outcome("done")


STEP_FUNCS: dict[str, StepFn] = {
    "account": step_account,
    "voice_agents": step_voice_agents,
    "phone_number": step_phone_number,
    "sms": step_sms,
    "widget": step_widget,
    "welcome_email": step_welcome_email,
    "test_call": step_test_call,
    "go_live": step_go_live,
}


async def run_provisioning(d: ProvisionDeps, tid: uuid.UUID) -> dict[str, str]:
    """Run every unfinished step in order. Returns {step: status}. Raises StepFailed (so the queue
    redelivers) while a failing step has attempts left. A failing optional step (sms, widget, welcome
    email) is recorded and the run moves on: it never holds up the number, test call or going live."""
    statuses: dict[str, str] = {}
    blocking = {k for k, _, b in svc.STEPS if b}
    for key in svc.STEP_KEYS:
        async with tenant_session(tid, d.voice.engine) as db:
            row = await svc.step(db, key)
            if row is None:  # tenants created before onboarding existed: nothing to run
                return statuses
            if row.status in svc.FINAL:
                statuses[key] = row.status
                continue
            if row.status == "failed" and (row.attempts >= MAX_ATTEMPTS or key not in blocking):
                statuses[key] = "failed"
                if key not in blocking:
                    continue
                return statuses
            svc.mark(row, "running", d.now())
        try:
            outcome = await STEP_FUNCS[key](d, tid)
        except Exception as exc:
            async with tenant_session(tid, d.voice.engine) as db:
                row = await svc.step(db, key)
                assert row is not None
                svc.mark(row, "failed", d.now(), error=f"{type(exc).__name__}: {exc}")
                attempts = row.attempts
            log.warning("onboarding.step_failed", step=key, attempts=attempts, error=type(exc).__name__)
            statuses[key] = "failed"
            if key not in blocking:
                continue
            if attempts < MAX_ATTEMPTS:
                raise StepFailed(f"{key} failed (attempt {attempts})") from exc
            return statuses
        async with tenant_session(tid, d.voice.engine) as db:
            row = await svc.step(db, key)
            assert row is not None
            svc.mark(row, outcome.status, d.now(), note=outcome.note, result=outcome.result)
        statuses[key] = outcome.status
    return statuses


async def handle(d: ProvisionDeps, body: dict[str, Any]) -> None:
    payload = body.get("payload") or body
    raw = payload.get("tenant_id") or body.get("tenant_id")
    if not raw:
        return
    tid = uuid.UUID(str(raw))
    etype = body.get("type")
    tenant = await _tenant(d, tid)
    if tenant.status == "onboarding":
        await run_provisioning(d, tid)
    elif etype == EventType.TENANT_CONFIG_CHANGED.value:
        # live/paused tenants: voice or language changes re-sync the agents; never buys a number
        await provision_tenant(d.voice, tid, buy_number=False)


@lru_cache
def deps() -> ProvisionDeps:
    from app.workers import postcall, voice

    return ProvisionDeps(voice=voice.deps(), email=postcall.deps().email)


@handler("provisioner")
async def provisioner(message: Message) -> None:
    await handle(deps(), message.body)
