"""Tenant isolation suite (spec 18.2): tenant A can never read or write tenant B."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config.effective import MemoryConfigCache
from app.core.db.session import platform_session, tenant_session
from app.core.models import Contact, Plan, Tenant
from app.core.seed import demo_tenant_id
from app.core.services.tenants import create_tenant
from app.main_api import create_app

pytestmark = pytest.mark.integration


async def _new_tenant(engine, shape="team") -> uuid.UUID:
    tid = uuid.uuid4()
    async with tenant_session(tid, engine) as db:
        await create_tenant(
            db, tenant_id=tid, name=f"T {tid.hex[:6]}", slug=f"t-{tid.hex}", business_shape=shape
        )
        db.add(Contact(tenant_id=tid, name=f"contact of {tid.hex[:6]}", phones=["+15550000000"]))
    return tid


@pytest.fixture
async def two_tenants(app_engine):
    return await _new_tenant(app_engine), await _new_tenant(app_engine)


async def _contacts(db: AsyncSession) -> list[Contact]:
    return list((await db.scalars(select(Contact))).all())


async def test_each_tenant_sees_only_its_rows(app_engine, two_tenants):
    a, b = two_tenants
    async with tenant_session(a, app_engine) as db:
        assert {c.tenant_id for c in await _contacts(db)} == {a}
        assert {t.id for t in (await db.scalars(select(Tenant))).all()} == {a}
        assert await db.get(Tenant, b) is None


async def test_cannot_insert_into_another_tenant(app_engine, two_tenants):
    a, b = two_tenants
    with pytest.raises(ProgrammingError, match="row-level security"):
        async with tenant_session(a, app_engine) as db:
            db.add(Contact(tenant_id=b, name="sneaky"))
            await db.flush()


async def test_cannot_update_or_delete_another_tenant(app_engine, two_tenants):
    a, b = two_tenants
    async with tenant_session(a, app_engine) as db:
        res = await db.execute(update(Contact).where(Contact.tenant_id == b).values(name="hacked"))
        assert res.rowcount == 0
        res = await db.execute(text("DELETE FROM contacts WHERE tenant_id = :b"), {"b": b})
        assert res.rowcount == 0
    async with tenant_session(b, app_engine) as db:
        assert all(c.name != "hacked" for c in await _contacts(db))
        assert len(await _contacts(db)) == 1


async def test_cannot_move_own_row_into_another_tenant(app_engine, two_tenants):
    a, b = two_tenants
    with pytest.raises(ProgrammingError, match="row-level security"):
        async with tenant_session(a, app_engine) as db:
            await db.execute(update(Contact).where(Contact.tenant_id == a).values(tenant_id=b))


async def test_raw_sql_with_wrong_or_missing_tenant_returns_zero_rows(app_engine, two_tenants):
    async with app_engine.connect() as conn:
        await conn.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": str(uuid.uuid4())})
        assert (await conn.execute(text("SELECT count(*) FROM contacts"))).scalar() == 0
        assert (await conn.execute(text("SELECT count(*) FROM tenants"))).scalar() == 0
        await conn.execute(text("SELECT set_config('app.tenant_id', '', false)"))
        assert (await conn.execute(text("SELECT count(*) FROM contacts"))).scalar() == 0
    async with platform_session(app_engine) as db:  # no tenant set at all
        assert await db.scalar(select(func.count()).select_from(Contact)) == 0


async def test_tenant_setting_does_not_leak_across_transactions(app_engine, two_tenants):
    a, _ = two_tenants
    async with tenant_session(a, app_engine) as db:
        assert len(await _contacts(db)) == 1
    async with app_engine.connect() as conn:  # same pool, next checkout
        assert (await conn.execute(text("SELECT current_setting('app.tenant_id', true)"))).scalar() in (
            None,
            "",
        )


async def test_app_user_cannot_bypass_via_partitions_or_platform_writes(app_engine):
    async with app_engine.connect() as conn:
        part = (
            await conn.execute(
                text(
                    "SELECT c.relname FROM pg_class c WHERE c.relkind = 'r' AND c.relispartition"
                    " AND c.relname LIKE 'interactions_%' LIMIT 1"
                )
            )
        ).scalar()
        with pytest.raises(DBAPIError, match="permission denied"):
            await conn.execute(text(f"SELECT * FROM {part}"))
    with pytest.raises(DBAPIError, match="permission denied"):
        async with platform_session(app_engine) as db:
            db.add(Plan(code=f"x{uuid.uuid4().hex[:6]}", name="free money"))
            await db.flush()


async def test_app_user_cannot_delete_tenants_or_rewrite_audit(app_engine, two_tenants):
    a, _ = two_tenants
    for stmt in ("DELETE FROM tenants", "UPDATE audit_log SET actor = 'x'", "DELETE FROM audit_log"):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with tenant_session(a, app_engine) as db:
                await db.execute(text(stmt))


async def test_api_tenant_a_cannot_see_tenant_b(app_engine, two_tenants, settings):
    a, b = two_tenants
    app = create_app(settings, health_checks={}, config_cache=MemoryConfigCache())
    app.state.db_engine = app_engine
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        me_a = (await client.get("/v1/tenants/me", headers={"x-tenant-id": str(a)})).json()
        me_b = (await client.get("/v1/tenants/me", headers={"x-tenant-id": str(b)})).json()
        assert me_a["id"] == str(a) and me_b["id"] == str(b)
        r = await client.get("/v1/tenants/me", headers={"x-tenant-id": str(uuid.uuid4())})
        assert r.status_code == 404
        cfg = (await client.get("/v1/config/effective", headers={"x-tenant-id": str(a)})).json()
        assert cfg["config"]["tenant_id"] == str(a)


async def test_demo_tenants_exist_and_are_isolated(app_engine):
    acme, sam = demo_tenant_id("acme-garage-doors"), demo_tenant_id("solo-sams-doors")
    async with tenant_session(acme, app_engine) as db:
        assert (await db.get(Tenant, acme)).name == "Acme Garage Doors"
        assert await db.get(Tenant, sam) is None
