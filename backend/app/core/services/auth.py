"""Identity lookups for sign-in: Clerk org -> tenant, user -> role. Platform-level reads go through one
narrow RLS policy (`org_lookup` on tenants, migration 0005), like the dialled-number lookup."""

from __future__ import annotations

import uuid

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.db.session import platform_session
from app.core.models import Tenant, User


async def tenant_for_clerk_org(org_id: str, engine: AsyncEngine | None = None) -> uuid.UUID | None:
    async with platform_session(engine) as db:
        await db.execute(text("SELECT set_config('app.lookup_clerk_org', :o, true)"), {"o": org_id})
        tid: uuid.UUID | None = await db.scalar(select(Tenant.id).where(Tenant.clerk_org_id == org_id))
    return tid


async def user_by_clerk_id(db: AsyncSession, clerk_user_id: str) -> User | None:
    user: User | None = await db.scalar(select(User).where(User.clerk_user_id == clerk_user_id))
    return user


async def user_by_id(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await db.get(User, user_id)
