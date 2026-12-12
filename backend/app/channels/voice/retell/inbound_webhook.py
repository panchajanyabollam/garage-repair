"""`call_inbound` webhook (BUILD_SPEC 2.3, 9.3): pick the agent for a ringing call, register the call.

Retell waits up to 10 s per attempt (3 attempts), then connects the number's bound agent, which is the
tenant's fallback agent. So a slow or failed answer here never drops a call; it only loses the Custom LLM.

- Known number, tenant answering normally, Custom LLM agent synced → that agent, with
  `metadata {tenant_id, conversation_id}` and `dynamic_variables {company_name, lang_hint}`.
- Paused/suspended/offboarded tenant, or no synced agent yet → the tenant's fallback agent (takes a message).
- Unknown number → the platform voicemail agent if configured, else no override (the bound agent answers).
Retries are deduped by call_id (`register_inbound_call` is idempotent).
"""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError

from app.channels.voice.retell import protocol as p
from app.channels.voice.retell.llm_ws import VoiceDeps
from app.core.db.session import tenant_session
from app.core.services import telephony
from app.core.services import tenants as tenant_svc
from app.observability.logging import bind_context, get_logger

log = get_logger(__name__)


async def handle_inbound(deps: VoiceDeps, body: p.InboundWebhook) -> p.InboundResponse:
    ci = body.call_inbound
    if ci.call_id:
        bind_context(call_id=ci.call_id)
    route = await telephony.resolve_number(ci.to_number, deps.engine)
    if route is None:
        log.warning("voice.inbound_unknown_number")
        agent = deps.settings.RETELL_PLATFORM_VOICEMAIL_AGENT_ID
        return p.InboundResponse(call_inbound=p.InboundDecision(override_agent_id=agent or None))
    bind_context(tenant_id=str(route.tenant_id))
    for attempt in (1, 2):  # a concurrent retry may insert the same call_id first
        try:
            return await _decide(deps, route, ci)
        except IntegrityError:
            if attempt == 2:
                raise
    raise AssertionError("unreachable")


async def _decide(deps: VoiceDeps, route: telephony.NumberRoute, ci: p.CallInbound) -> p.InboundResponse:
    async with tenant_session(route.tenant_id, deps.engine) as db:
        tenant = await telephony.tenant(db, route.tenant_id)
        agent = await telephony.voice_agent(db)
        fallback = await telephony.fallback_agent(db)
        fallback_id = (fallback.retell_agent_id if fallback else None) or route.fallback_agent_id
        if tenant is None:
            return p.InboundResponse(call_inbound=p.InboundDecision(override_agent_id=fallback_id))
        cfg = await tenant_svc.get_effective_config(db, route.tenant_id, None)
        normal = tenant.status in telephony.ANSWERING_STATUSES and agent is not None
        metadata: dict[str, str] = {"tenant_id": str(route.tenant_id)}
        if ci.call_id:
            _, conv = await telephony.register_inbound_call(
                db,
                route.tenant_id,
                provider_call_id=ci.call_id,
                from_e164=ci.from_number,
                to_e164=ci.to_number,
                config_version=cfg.config_version,
                now=deps.now(),
            )
            metadata["conversation_id"] = str(conv.id)
    if not normal:
        log.info("voice.inbound_fallback", status=tenant.status, has_agent=agent is not None)
        metadata["mode"] = "fallback"
        return p.InboundResponse(
            call_inbound=p.InboundDecision(override_agent_id=fallback_id, metadata=metadata)
        )
    assert agent is not None
    return p.InboundResponse(
        call_inbound=p.InboundDecision(
            override_agent_id=agent.retell_agent_id,
            dynamic_variables={"company_name": cfg.company_name, "lang_hint": cfg.languages[0]},
            metadata=metadata,
        )
    )
