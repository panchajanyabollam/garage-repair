"""Tenant lifecycle and settings. Every function takes a tenant-scoped session (RLS applies)."""

from __future__ import annotations

import uuid
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config.effective import (
    ConfigCache,
    EffectiveConfig,
    TenantFacts,
    build_effective_config,
    deep_merge,
)
from app.core.events.outbox import emit
from app.core.events.types import EventType
from app.core.models import Tenant, TenantSettings, TenantSettingsHistory
from app.core.services.errors import Invalid
from app.core.services.packs import get_pack_definition


def valid_timezone(name: str) -> str:
    """An IANA zone the server can load (tzdata), e.g. America/Chicago."""
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise Invalid(f"unknown time zone: {name!r}") from exc
    return name


CONFIG_CACHE_TTL_S = 3600


def tenant_facts(tenant: Tenant) -> TenantFacts:
    return TenantFacts(
        tenant_id=tenant.id,
        company_name=tenant.name,
        timezone=tenant.timezone,
        locale_default=tenant.locale_default,
        languages=list(tenant.languages),
        business_shape=tenant.business_shape,
        pack_key=tenant.vertical_pack_key,
        pack_version=tenant.pack_version,
    )


async def get_tenant(session: AsyncSession, tenant_id: uuid.UUID) -> Tenant:
    tenant = await session.get(Tenant, tenant_id)
    if tenant is None:  # not found OR not visible under RLS: same answer either way
        raise LookupError("tenant not found")
    return tenant


async def compute_effective_config(
    session: AsyncSession,
    tenant: Tenant,
    settings_override: dict[str, Any] | None = None,
    policies_override: dict[str, Any] | None = None,
) -> EffectiveConfig:
    ts = await session.get(TenantSettings, tenant.id)
    pack_def = await get_pack_definition(session, tenant.vertical_pack_key, tenant.pack_version)
    return build_effective_config(
        tenant_facts(tenant),
        pack_def,
        settings_override if settings_override is not None else (ts.settings if ts else {}),
        policies_override if policies_override is not None else (ts.policies if ts else {}),
    )


async def get_effective_config(
    session: AsyncSession, tenant_id: uuid.UUID, cache: ConfigCache | None = None
) -> EffectiveConfig:
    if cache is not None:
        cached = await cache.get(tenant_id)
        if cached:
            return EffectiveConfig.model_validate_json(cached)
    config = await compute_effective_config(session, await get_tenant(session, tenant_id))
    if cache is not None:
        await cache.set(tenant_id, config.model_dump_json(), CONFIG_CACHE_TTL_S)
    return config


async def create_tenant(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    name: str,
    slug: str,
    business_shape: str,
    timezone: str = "America/Chicago",
    languages: list[str] | None = None,
    pack_key: str = "garage_doors",
    pack_version: int = 1,
    service_area: dict[str, Any] | None = None,
    address: dict[str, Any] | None = None,
    settings: dict[str, Any] | None = None,
    policies: dict[str, Any] | None = None,
    actor: str = "system",
) -> tuple[Tenant, EffectiveConfig]:
    """`session` must be scoped to `tenant_id` already (tenant_session(tenant_id))."""
    tenant = Tenant(
        id=tenant_id,
        name=name,
        slug=slug,
        business_shape=business_shape,
        timezone=timezone,
        languages=languages or ["en", "es"],
        vertical_pack_key=pack_key,
        pack_version=pack_version,
        service_area=service_area or {},
        address=address,
    )
    session.add(tenant)
    settings, policies = settings or {}, policies or {}
    config = await compute_effective_config(session, tenant, settings, policies)  # validate before saving
    session.add(TenantSettings(tenant_id=tenant_id, version=1, settings=settings, policies=policies))
    session.add(
        TenantSettingsHistory(
            tenant_id=tenant_id, version=1, settings=settings, policies=policies, changed_by=actor
        )
    )
    await session.flush()
    await emit(session, tenant_id, EventType.TENANT_CREATED, {"tenant_id": str(tenant_id)})
    return tenant, config


async def update_tenant_settings(
    session: AsyncSession,
    tenant_id: uuid.UUID,
    *,
    settings_patch: dict[str, Any] | None = None,
    policies_patch: dict[str, Any] | None = None,
    business_shape: str | None = None,
    timezone: str | None = None,
    actor: str,
    cache: ConfigCache | None = None,
) -> EffectiveConfig:
    """Deep-merge patches onto the tenant's overrides, validate the result, bump the version, keep history.

    Switching business shape (solo <-> team) is just this call with `business_shape=...`.
    """
    tenant = await get_tenant(session, tenant_id)
    if business_shape is not None:
        tenant.business_shape = business_shape
    if timezone is not None:
        tenant.timezone = valid_timezone(timezone)
    ts = await session.scalar(
        select(TenantSettings).where(TenantSettings.tenant_id == tenant_id).with_for_update()
    )
    if ts is None:
        raise LookupError("tenant settings not found")
    new_settings = deep_merge(ts.settings, settings_patch or {})
    new_policies = deep_merge(ts.policies, policies_patch or {})
    config = await compute_effective_config(session, tenant, new_settings, new_policies)
    ts.settings, ts.policies, ts.version = new_settings, new_policies, ts.version + 1
    session.add(
        TenantSettingsHistory(
            tenant_id=tenant_id,
            version=ts.version,
            settings=new_settings,
            policies=new_policies,
            changed_by=actor,
        )
    )
    await session.flush()
    # Retell agents carry voice + language settings: the provisioner re-syncs them (BUILD_SPEC 9.1).
    await emit(
        session,
        tenant_id,
        EventType.TENANT_CONFIG_CHANGED,
        {"tenant_id": str(tenant_id), "config_version": config.config_version},
    )
    if cache is not None:
        await cache.delete(tenant_id)
    return config
