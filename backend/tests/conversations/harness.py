"""Run a scripted conversation end to end: fresh tenant, frozen clock, in-process core API, agent runtime."""

from __future__ import annotations

import copy
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import yaml

from app.agent.core_client import CoreClient
from app.agent.llm.router import LLMRouter
from app.agent.llm.types import LLMClient
from app.agent.runtime import AgentEnd, AgentRuntime, AgentText, AgentTransfer
from app.agent.session import Session
from app.core.config.effective import MemoryConfigCache
from app.core.config.packs import TestConversation, VerticalPack
from app.core.seed import DEMO_TENANTS, seed_tenant
from app.core.services.holds import MemoryHoldStore
from app.integrations.fakes.llm import ScriptedReceptionistLLM
from app.main_api import create_app
from app.settings import Settings, get_settings

TZ = ZoneInfo("America/Chicago")  # demo tenants' timezone


def next_monday(today: date | None = None) -> date:
    today = today or datetime.now(TZ).date()
    return today + timedelta(days=(7 - today.weekday()) or 7)


def clock_for(when: str) -> datetime:
    at = time(9, 30) if when == "in_hours" else time(21, 0)
    return datetime.combine(next_monday(), at, TZ).astimezone(UTC)


@dataclass
class Result:
    session: Session
    said: list[str] = field(default_factory=list)
    transfers: list[AgentTransfer] = field(default_factory=list)
    ended: bool = False

    @property
    def text(self) -> str:
        return " ".join(self.said)


@dataclass
class World:
    settings: Settings
    tenant_id: uuid.UUID
    app: object
    runtime: AgentRuntime
    core_factory: Callable[[uuid.UUID], CoreClient]

    def core(self) -> CoreClient:
        return self.core_factory(self.tenant_id)

    async def converse(self, channel: str, phone: str | None, turns: list[str]) -> Result:
        session, greeting = await self.runtime.start(self.tenant_id, channel, phone)
        res = Result(session=session, said=[greeting] if greeting else [])
        for text in turns:
            if res.session.ended:
                break
            async for ev in self.runtime.turn(session.conversation_id, text):
                if isinstance(ev, AgentText):
                    res.said.append(ev.text)
                elif isinstance(ev, AgentTransfer):
                    res.transfers.append(ev)
                elif isinstance(ev, AgentEnd):
                    res.ended = True
            res.session = await self.runtime.store.load(session.conversation_id) or res.session
        return res

    async def close(self) -> None:
        await self.runtime.aclose()


async def make_world(
    settings: Settings,
    app_engine,
    *,
    when: str = "in_hours",
    llm: LLMClient | None = None,
    fallback: LLMClient | None = None,
    first_token_timeout_s: float = 1.5,
    tenant: str = "acme-garage-doors",
    oncall: bool = True,
    wrap_core: Callable[[CoreClient], CoreClient] | None = None,
) -> World:
    spec = copy.deepcopy(next(t for t in DEMO_TENANTS if t["slug"] == tenant))
    tid = uuid.uuid4()
    spec["slug"] = f"{spec['slug']}-{tid.hex[:12]}"
    if not oncall:  # nobody to ring at all: no on-call tech and no owner/office phone
        for tech in spec["techs"]:
            tech["on_call"] = False
        for user in spec["users"]:
            user.pop("phone", None)
    await seed_tenant(spec, app_engine, tenant_id=tid)
    now = clock_for(when)
    app = create_app(
        settings,
        health_checks={},
        config_cache=MemoryConfigCache(),
        hold_store=MemoryHoldStore(),
        clock=lambda: now,
    )
    app.state.db_engine = app_engine
    transport = httpx.ASGITransport(app=app)

    def core_factory(t: uuid.UUID) -> CoreClient:
        c = CoreClient(settings, t, transport=transport, base_url="http://core")
        return wrap_core(c) if wrap_core else c

    router = LLMRouter(llm or ScriptedReceptionistLLM(), fallback, first_token_timeout_s)
    runtime = AgentRuntime(settings, router, core_factory)
    return World(settings, tid, app, runtime, core_factory)


async def given_existing_booking(world: World, phone: str, name: str = "Maria Lopez") -> str:
    core = world.core()
    try:
        avail = await core.post("/check_availability", {"urgency": "routine"})
        w = avail["windows"][0]
        res = await core.post(
            "/create_booking",
            {
                "customer_name": name,
                "phone": phone,
                "address": {"line1": "12 Oak Street", "city": "Springfield"},
                "problem_description": "opener not working",
                "job_type": "opener_repair",
                "urgency": "routine",
                "window_start": w["window_start"],
                "hold_token": w["hold_token"],
                "source": "call",
            },
        )
        return str(res["booking_id"])
    finally:
        await core.aclose()


def pack_conversations() -> list[TestConversation]:
    out: list[TestConversation] = []
    for f in sorted(Path(get_settings().PACKS_DIR).glob("*/v*.yaml")):
        out += VerticalPack.model_validate(yaml.safe_load(f.read_text())).test_conversations
    return out
