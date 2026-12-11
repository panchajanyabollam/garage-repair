"""Database engines and sessions.

- `tenant_session(tenant_id)`: the only way request code touches tenant data. Opens a transaction as
  `app_user` and runs `set_config('app.tenant_id', ..., true)` (transaction-local, like SET LOCAL) so RLS
  scopes every statement.
- `platform_session()`: app_user with no tenant set; sees platform tables only (tenant tables return 0 rows).
- `admin_session()`: `admin_user` (BYPASSRLS) for the admin console. Callers must write `audit_log`.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.settings import get_settings


@lru_cache
def app_engine() -> AsyncEngine:
    return create_async_engine(get_settings().DATABASE_URL, pool_pre_ping=True)


@lru_cache
def admin_engine() -> AsyncEngine:
    return create_async_engine(get_settings().DATABASE_ADMIN_URL, pool_pre_ping=True)


def _maker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def set_tenant(session: AsyncSession, tenant_id: uuid.UUID) -> None:
    await session.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_id)})


@asynccontextmanager
async def tenant_session(
    tenant_id: uuid.UUID, engine: AsyncEngine | None = None
) -> AsyncIterator[AsyncSession]:
    async with _maker(engine or app_engine())() as session, session.begin():
        await set_tenant(session, tenant_id)
        yield session


@asynccontextmanager
async def platform_session(engine: AsyncEngine | None = None) -> AsyncIterator[AsyncSession]:
    async with _maker(engine or app_engine())() as session, session.begin():
        yield session


@asynccontextmanager
async def admin_session(engine: AsyncEngine | None = None) -> AsyncIterator[AsyncSession]:
    async with _maker(engine or admin_engine())() as session, session.begin():
        yield session
