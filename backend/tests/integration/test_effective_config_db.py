"""Effective config against the database: demo tenants validate, versioning, history, cache busting."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core.config.effective import InvalidConfigError, MemoryConfigCache
from app.core.db.session import tenant_session
from app.core.models import TenantSettings, TenantSettingsHistory
from app.core.seed import demo_tenant_id
from app.core.services.tenants import create_tenant, get_effective_config, update_tenant_settings

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(("slug", "shape"), [("acme-garage-doors", "team"), ("solo-sams-doors", "solo")])
async def test_demo_tenant_effective_config_validates_and_is_versioned(app_engine, slug, shape):
    tid = demo_tenant_id(slug)
    async with tenant_session(tid, app_engine) as db:
        first = await get_effective_config(db, tid)
        again = await get_effective_config(db, tid)
    assert first.business_shape == shape
    assert first.pack.key == "garage_doors"
    assert len(first.config_version) == 16
    assert first.config_version == again.config_version


async def test_demo_tenants_get_their_shape_policies(app_engine):
    async with tenant_session(demo_tenant_id("acme-garage-doors"), app_engine) as db:
        acme = await get_effective_config(db, demo_tenant_id("acme-garage-doors"))
    async with tenant_session(demo_tenant_id("solo-sams-doors"), app_engine) as db:
        sam = await get_effective_config(db, demo_tenant_id("solo-sams-doors"))
    assert acme.policies.transfer_policy.ring_sequence == ["oncall", "owner"]
    assert acme.settings.scheduling.crew_capacity == 2
    assert sam.policies.transfer_policy.ring_sequence == ["owner"]
    assert sam.agent_name == "Sam's assistant"


async def test_update_bumps_version_keeps_history_and_busts_cache(app_engine):
    tid = uuid.uuid4()
    cache = MemoryConfigCache()
    async with tenant_session(tid, app_engine) as db:
        _, cfg = await create_tenant(
            db, tenant_id=tid, name="Shape Co", slug=f"s-{tid.hex}", business_shape="solo"
        )
    async with tenant_session(tid, app_engine) as db:
        cached = await get_effective_config(db, tid, cache)
        assert tid in cache.data and cached.config_version == cfg.config_version
        new = await update_tenant_settings(
            db,
            tid,
            business_shape="team",
            policies_patch={"booking_policy": {"max_days_ahead": 21}},
            actor="test",
            cache=cache,
        )
        assert tid not in cache.data
        assert new.config_version != cfg.config_version
        assert new.policies.transfer_policy.ring_sequence == ["oncall", "owner"]  # switched shape
        assert new.policies.booking_policy.max_days_ahead == 21
        ts = await db.get(TenantSettings, tid)
        assert ts.version == 2
        versions = (
            await db.scalars(
                select(TenantSettingsHistory.version).where(TenantSettingsHistory.tenant_id == tid)
            )
        ).all()
        assert sorted(versions) == [1, 2]


async def test_invalid_update_is_rejected_and_nothing_changes(app_engine):
    tid = uuid.uuid4()
    async with tenant_session(tid, app_engine) as db:
        await create_tenant(db, tenant_id=tid, name="Bad Co", slug=f"b-{tid.hex}", business_shape="team")
    with pytest.raises(InvalidConfigError):
        async with tenant_session(tid, app_engine) as db:
            await update_tenant_settings(
                db, tid, policies_patch={"transfer_policy": {"retries": 99}}, actor="t"
            )
    async with tenant_session(tid, app_engine) as db:
        assert (await db.get(TenantSettings, tid)).version == 1
