"""Create and sync a tenant's Retell setup (BUILD_SPEC 9.1, 9.2, 9.5). Safe to run again: it updates.

Per tenant:
1. **Voice agent**: one Custom LLM agent pointing at our WebSocket. Tenants with English and Spanish get a
   single multilingual agent (Retell `language` as a list), so a caller can switch language mid-call.
2. **Fallback agent**: a Retell-hosted single-prompt agent (Retell LLM, no dependency on our servers) that
   takes name, number, address and problem, tells emergencies the owner will call right away, and ends.
3. **Number**: bought through Retell (tenant's area code, then the fallbacks given), bound to the fallback
   agent as its inbound agent, with our `call_inbound` webhook that switches healthy calls to the voice agent.

Released with `release_number` on offboarding. Runs from the `provisioner` worker (tenant.created,
tenant.config_changed) and from `python -m app.cli retell-provision`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from app.channels.voice.retell.llm_ws import VoiceDeps
from app.core.config.effective import EffectiveConfig
from app.core.db.session import tenant_session
from app.core.services import telephony
from app.core.services import tenants as tenant_svc
from app.integrations.telephony.retell_api import RetellAPIError
from app.observability.logging import get_logger

log = get_logger(__name__)

LOCALES = {"en": "en-US", "es": "es-ES"}
WEBHOOK_EVENTS = [
    "call_started",
    "call_ended",
    "call_analyzed",
    "transfer_started",
    "transfer_bridged",
    "transfer_cancelled",
    "transfer_ended",
]

FALLBACK_PROMPT = """You are the backup receptionist for {company}, a {trade} company. Our main system is \
briefly unavailable, so your only job is to take a message.
- Collect: the caller's name, callback number (confirm the number they are calling from), \
the service address, and a short description of the problem.
- If anything sounds dangerous or urgent (someone trapped, a door stuck open at night, a broken spring \
with the door hanging, a car trapped), say: "I'm marking this urgent and the owner will call you right away."
- Never give repair advice, prices, or appointment times. Never promise a specific arrival time.
- Speak the caller's language (English or Spanish). Keep it short and friendly.
- When you have the details, read them back, say someone will call back soon, thank them, and end the call."""


@dataclass
class ProvisionResult:
    voice_agent_id: str
    fallback_agent_id: str
    numbers: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)


def language_value(languages: list[str]) -> tuple[str, str | list[str]]:
    """(our label, Retell `language`): 'multi' + list of locales for more than one language."""
    if len(languages) > 1:
        return "multi", [LOCALES.get(lang, "en-US") for lang in languages]
    lang = languages[0] if languages else "en"
    return lang, LOCALES.get(lang, "en-US")


def voice_agent_body(deps: VoiceDeps, cfg: EffectiveConfig) -> dict[str, Any]:
    s = deps.settings
    v = cfg.settings.voice
    _, language = language_value(cfg.languages)
    main = cfg.languages[0] if cfg.languages else "en"
    voice_id = v.voice_id or (s.RETELL_DEFAULT_VOICE_ES if main == "es" else s.RETELL_DEFAULT_VOICE_EN)
    body: dict[str, Any] = {
        "agent_name": f"{cfg.company_name} (DoorDesk)",
        "response_engine": {"type": "custom-llm", "llm_websocket_url": s.RETELL_LLM_WS_URL},
        "voice_id": voice_id,
        "language": language,
        "webhook_url": s.RETELL_EVENTS_URL,
        "webhook_events": WEBHOOK_EVENTS,
        "responsiveness": v.responsiveness,
        "interruption_sensitivity": v.interruption_sensitivity,
        "enable_backchannel": v.enable_backchannel,
        "end_call_after_silence_ms": v.end_call_after_silence_ms,
        "max_call_duration_ms": v.max_call_duration_ms,
        "reminder_trigger_ms": v.reminder_trigger_ms,
        "reminder_max_count": v.reminder_max_count,
        "data_storage_setting": "everything"
        if cfg.policies.recording_policy.record
        else "basic_attributes_only",
    }
    if v.ambient_sound:
        body["ambient_sound"] = v.ambient_sound
    return body


def fallback_llm_body(cfg: EffectiveConfig) -> dict[str, Any]:
    greeting = cfg.pack.greeting.en.format(company=cfg.company_name, agent_name=cfg.agent_name)
    return {
        "general_prompt": FALLBACK_PROMPT.format(
            company=cfg.company_name, trade=cfg.pack.trade_name.en.lower()
        ),
        "begin_message": greeting,
        "start_speaker": "agent",
        "general_tools": [{"type": "end_call", "name": "end_call", "description": "End the call."}],
    }


async def provision_tenant(
    deps: VoiceDeps,
    tenant_id: uuid.UUID,
    *,
    area_codes: list[int] | None = None,
    buy_number: bool = True,
    adopt_number: str | None = None,
) -> ProvisionResult:
    api = deps.retell
    async with tenant_session(tenant_id, deps.engine) as db:
        cfg = await tenant_svc.get_effective_config(db, tenant_id, None)
        agent_row = await telephony.voice_agent(db)
        fb_row = await telephony.fallback_agent(db)
        existing = [n for n in await telephony.numbers(db) if n.status != "released"]
        fb_llm_id = fb_row.retell_llm_id if fb_row else None
    actions: list[str] = []
    label, _ = language_value(cfg.languages)
    body = voice_agent_body(deps, cfg)

    # 1. voice agent
    if agent_row and agent_row.retell_agent_id:
        voice_id = agent_row.retell_agent_id
        if agent_row.config_version != cfg.config_version:
            await api.update_agent(voice_id, body)
            actions.append("voice_agent_updated")
    else:
        voice_id = (await api.create_agent(body))["agent_id"]
        actions.append("voice_agent_created")

    # 2. fallback agent (Retell LLM + agent)
    llm_body = fallback_llm_body(cfg)
    if fb_row and fb_row.retell_agent_id and fb_llm_id:
        fallback_id = fb_row.retell_agent_id
        if fb_row.config_version != cfg.config_version:
            await api.update_retell_llm(fb_llm_id, llm_body)
            await api.update_agent(fallback_id, {"voice_id": body["voice_id"], "language": body["language"]})
            actions.append("fallback_agent_updated")
    else:
        fb_llm_id = (await api.create_retell_llm(llm_body))["llm_id"]
        fb_agent = await api.create_agent(
            {
                "agent_name": f"{cfg.company_name} (DoorDesk fallback)",
                "response_engine": {"type": "retell-llm", "llm_id": fb_llm_id},
                "voice_id": body["voice_id"],
                "language": body["language"],
                "webhook_url": deps.settings.RETELL_EVENTS_URL,
                "webhook_events": ["call_started", "call_ended", "call_analyzed"],
                "end_call_after_silence_ms": body["end_call_after_silence_ms"],
                "max_call_duration_ms": 600_000,
            }
        )
        fallback_id = fb_agent["agent_id"]
        actions.append("fallback_agent_created")

    # 3. numbers: buy one if the tenant has none, then (re)bind every number
    binding = {
        "inbound_agents": [{"agent_id": fallback_id, "weight": 1}],
        "inbound_webhook_url": deps.settings.RETELL_INBOUND_URL,
        "nickname": f"{cfg.company_name} main"[:60],
    }
    numbers = [n.e164 for n in existing]
    if not numbers and adopt_number:
        await api.update_phone_number(adopt_number, binding)
        numbers.append(adopt_number)
        actions.append("number_adopted")
    elif not numbers and buy_number:
        bought = await _buy(api, area_codes or [], binding)
        numbers.append(bought)
        actions.append("number_bought")
    else:
        for e164 in numbers:
            await api.update_phone_number(e164, binding)
        if numbers:
            actions.append("numbers_rebound")

    async with tenant_session(tenant_id, deps.engine) as db:
        now = deps.now()
        await telephony.upsert_retell_agent(
            db,
            tenant_id,
            language=label,
            retell_agent_id=voice_id,
            voice_id=body["voice_id"],
            config_version=cfg.config_version,
            now=now,
        )
        await telephony.upsert_retell_agent(
            db,
            tenant_id,
            language="fallback",
            retell_agent_id=fallback_id,
            voice_id=body["voice_id"],
            retell_llm_id=fb_llm_id,
            config_version=cfg.config_version,
            now=now,
        )
        for e164 in numbers:
            await telephony.upsert_number(
                db,
                tenant_id,
                e164,
                {"inbound_agent_id": fallback_id, "fallback_agent_id": fallback_id, "status": "active"},
            )
    log.info("voice.provisioned", tenant_id=str(tenant_id), actions=actions)
    return ProvisionResult(voice_id, fallback_id, numbers, actions)


async def _buy(api: Any, area_codes: list[int], binding: dict[str, Any]) -> str:
    tried: list[int | None] = [*area_codes, None]  # None: any US number
    last: RetellAPIError | None = None
    for code in tried:
        body = {**binding, **({"area_code": code} if code else {})}
        try:
            out = await api.create_phone_number(body)
            return str(out["phone_number"])
        except RetellAPIError as exc:
            last = exc
            log.warning("voice.number_unavailable", area_code=code)
    assert last is not None
    raise last


async def release_number(deps: VoiceDeps, tenant_id: uuid.UUID, e164: str) -> None:
    await deps.retell.delete_phone_number(e164)
    async with tenant_session(tenant_id, deps.engine) as db:
        await telephony.upsert_number(db, tenant_id, e164, {"status": "released"})


async def unassign_number(deps: VoiceDeps, e164: str) -> uuid.UUID | None:
    """Take a number away from its company without deleting it from Retell: it stays on the account,
    answered by no agent, so the next company that signs up adopts it (RETELL_ADOPT_UNASSIGNED_NUMBERS)
    instead of buying one. Returns the company that had it, or None if no company had it."""
    route = await telephony.resolve_number(e164, deps.engine)
    await deps.retell.update_phone_number(e164, {"inbound_agents": None, "outbound_agents": None})
    if route is None:
        return None
    async with tenant_session(route.tenant_id, deps.engine) as db:
        await telephony.upsert_number(db, route.tenant_id, e164, {"status": "released"})
    log.info("voice.number_unassigned", tenant_id=str(route.tenant_id))
    return route.tenant_id
