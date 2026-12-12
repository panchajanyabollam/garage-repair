"""Demo data (spec phase 1): plans, published packs, and two demo tenants. Idempotent.

- "Acme Garage Doors": team shape, two techs (one on call), Mon-Sat hours, two crews.
- "Solo Sam's Doors": solo shape, owner-operator.

Tenant ids are deterministic (uuid5 of the slug) so re-running finds the same rows under RLS.
Run: `python -m app.core.seed` (the compose `migrate` service runs it after migrations).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.db.session import admin_session, tenant_session
from app.core.models import BusinessHours, OncallSchedule, PhoneVerification, Plan, Technician, Tenant, User
from app.core.services.packs import publish_all_pack_files
from app.core.services.tenants import create_tenant, get_effective_config

DEMO_NAMESPACE = uuid.UUID("6f1d3c1e-6b0e-4f7e-9a7b-0d0e5d00d0e5")

PLANS: list[dict[str, Any]] = [  # prices/limits are placeholders (open product input)
    {
        "code": "tier1",
        "name": "Never Miss a Call",
        "included_minutes": 500,
        "features": {"voice": True, "transfer": True, "summaries": True, "weekly_report": "basic"},
        "limits": {"numbers": 1, "users": 5, "locations": 1},
    },
    {
        "code": "tier2",
        "name": "Lead",
        "included_minutes": 1000,
        "features": {
            "voice": True,
            "transfer": True,
            "summaries": True,
            "weekly_report": "full",
            "leads": True,
            "chat_widget": True,
            "sms_conversations": True,
            "quote_followup": True,
            "reviews": True,
        },
        "limits": {"numbers": 3, "users": 15, "locations": 2},
    },
    {
        "code": "tier3",
        "name": "Scale",
        "included_minutes": 2500,
        "features": {
            "voice": True,
            "transfer": True,
            "summaries": True,
            "weekly_report": "full",
            "leads": True,
            "chat_widget": True,
            "sms_conversations": True,
            "quote_followup": True,
            "reviews": True,
            "crm": True,
            "call_scoring": True,
            "dispatch": True,
            "photo_diagnosis": True,
            "memberships": True,
        },
        "limits": {"numbers": 10, "users": 50, "locations": 10},
    },
]

WEEKDAY_HOURS = {
    0: ("07:00", "18:00"),
    1: ("07:00", "18:00"),
    2: ("07:00", "18:00"),
    3: ("07:00", "18:00"),
    4: ("07:00", "18:00"),
    5: ("08:00", "14:00"),
}

DEMO_TENANTS: list[dict[str, Any]] = [
    {
        "slug": "acme-garage-doors",
        "name": "Acme Garage Doors",
        "business_shape": "team",
        "service_area": {
            "zips": ["62701", "62702", "62703", "62704"],
            "cities": ["Springfield", "Chatham", "Rochester"],
            "radius_km": 40,
            "center": {"lat": 39.7817, "lng": -89.6501},
        },
        "address": {"line1": "100 Industrial Pkwy", "city": "Springfield", "state": "IL", "zip": "62701"},
        "settings": {"scheduling": {"crew_capacity": 2}},
        "users": [
            {"name": "Alice Acme", "email": "owner@acme.example", "phone": "+15550100009", "role": "owner"},
            {"name": "Olivia Office", "email": "office@acme.example", "role": "office"},
            {
                "name": "Dave Miller",
                "email": "dave@acme.example",
                "phone": "+15550100001",
                "role": "technician",
            },
            {
                "name": "Rosa Garcia",
                "email": "rosa@acme.example",
                "phone": "+15550100002",
                "role": "technician",
            },
        ],
        "techs": [
            {
                "name": "Dave Miller",
                "phone": "+15550100001",
                "skills": ["springs", "cables_tracks", "openers"],
                "on_call": True,
                "user_email": "dave@acme.example",
            },
            {
                "name": "Rosa Garcia",
                "phone": "+15550100002",
                "skills": ["openers", "sales"],
                "on_call": False,
                "user_email": "rosa@acme.example",
            },
        ],
    },
    {
        "slug": "solo-sams-doors",
        "name": "Solo Sam's Doors",
        "business_shape": "solo",
        "service_area": {
            "zips": ["62707", "62711"],
            "cities": ["Springfield"],
            "radius_km": 25,
            "center": {"lat": 39.80, "lng": -89.60},
        },
        "address": {"line1": "7 Maple Ct", "city": "Springfield", "state": "IL", "zip": "62711"},
        "settings": {"agent_name": "Sam's assistant"},
        "users": [
            {"name": "Sam Solo", "email": "sam@solosams.example", "phone": "+15550200001", "role": "owner"}
        ],
        "techs": [
            {
                "name": "Sam Solo",
                "phone": "+15550200001",
                "skills": ["springs", "cables_tracks", "openers"],
                "on_call": True,
                "user_email": "sam@solosams.example",
            }
        ],
    },
]


def demo_tenant_id(slug: str) -> uuid.UUID:
    return uuid.uuid5(DEMO_NAMESPACE, slug)


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


async def seed_platform(admin_engine: AsyncEngine | None = None) -> None:
    async with admin_session(admin_engine) as admin:
        await publish_all_pack_files(admin)
        for spec in PLANS:
            plan = await admin.scalar(select(Plan).where(Plan.code == spec["code"]))
            if plan is None:
                admin.add(Plan(**spec))
            else:
                for k, v in spec.items():
                    setattr(plan, k, v)


async def seed_tenant(
    spec: dict[str, Any], engine: AsyncEngine | None = None, tenant_id: uuid.UUID | None = None
) -> tuple[uuid.UUID, str]:
    """Create a tenant from a demo spec (idempotent). Tests pass their own `tenant_id` and a unique slug."""
    tenant_id = tenant_id or demo_tenant_id(spec["slug"])
    async with tenant_session(tenant_id, engine) as db:
        existing = await db.get(Tenant, tenant_id)
        if existing is None:
            await create_tenant(
                db,
                tenant_id=tenant_id,
                name=spec["name"],
                slug=spec["slug"],
                business_shape=spec["business_shape"],
                service_area=spec["service_area"],
                address=spec["address"],
                settings=spec["settings"],
                actor="seed",
            )
            for weekday, (open_, close) in WEEKDAY_HOURS.items():
                db.add(
                    BusinessHours(
                        tenant_id=tenant_id, weekday=weekday, open_time=_t(open_), close_time=_t(close)
                    )
                )
            users = {u["email"]: User(tenant_id=tenant_id, **u) for u in spec["users"]}
            db.add_all(users.values())
            await db.flush()
            now = datetime.now(UTC)
            for tech in spec["techs"]:
                fields = {k: v for k, v in tech.items() if k not in ("on_call", "user_email")}
                linked = users.get(tech.get("user_email", ""))
                t = Technician(tenant_id=tenant_id, user_id=linked.id if linked else None, **fields)
                on_call = tech["on_call"]
                db.add(t)
                await db.flush()
                if on_call:
                    db.add(
                        OncallSchedule(
                            tenant_id=tenant_id,
                            technician_id=t.id,
                            starts_at=now,
                            ends_at=now + timedelta(days=365),
                            priority=1,
                        )
                    )
            # Demo staff phones count as verified (real companies verify by phone call).
            phones = {u.get("phone") for u in spec["users"]} | {t.get("phone") for t in spec["techs"]}
            for e164 in sorted(x for x in phones if x):
                db.add(
                    PhoneVerification(
                        tenant_id=tenant_id,
                        e164=e164,
                        code_hash="seed",
                        status="verified",
                        attempts=0,
                        expires_at=now,
                        verified_at=now,
                    )
                )
        else:
            await _backfill_people(db, tenant_id, spec)
        config = await get_effective_config(db, tenant_id)
    return tenant_id, config.config_version


async def _backfill_people(db: AsyncSession, tenant_id: uuid.UUID, spec: dict[str, Any]) -> None:
    """Demo tenants seeded before technician logins existed get the new users and tech links."""
    have = {u.email: u for u in (await db.scalars(select(User))).all()}
    for u in spec["users"]:
        if u["email"] not in have:
            user = User(tenant_id=tenant_id, **u)
            db.add(user)
            have[u["email"]] = user
    await db.flush()
    techs = {t.name: t for t in (await db.scalars(select(Technician))).all()}
    for tech in spec["techs"]:
        t = techs.get(tech["name"])
        linked = have.get(tech.get("user_email", ""))
        if t is not None and linked is not None and t.user_id is None:
            t.user_id = linked.id
    await db.flush()


async def seed_all(
    engine: AsyncEngine | None = None, admin_engine: AsyncEngine | None = None
) -> dict[str, Any]:
    await seed_platform(admin_engine)
    out = {}
    for spec in DEMO_TENANTS:
        tenant_id, version = await seed_tenant(spec, engine)
        out[spec["slug"]] = {"tenant_id": str(tenant_id), "config_version": version}
    return out


def main() -> None:
    import json
    import sys

    if "--platform-only" in sys.argv:  # production: plans + packs, no demo companies
        asyncio.run(seed_platform())
        print("platform seeded")
        return
    print(json.dumps(asyncio.run(seed_all()), indent=2))


if __name__ == "__main__":
    main()
