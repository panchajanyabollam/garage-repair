"""Effective config (spec 7.1).

    platform defaults -> vertical pack (pinned version) -> business-shape preset -> tenant overrides

deep-merged, validated by `EffectiveConfig`, versioned by a content hash, cached (Redis), and busted on
change. Every call/conversation records `config_version`.
"""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict

from app.core.config.packs import VerticalPack, parse_pack
from app.core.config.policies import PACK_OVERRIDABLE_KEYS, Policies, TenantSettingsModel

CONFIG_DIR = Path(__file__).resolve().parents[3] / "config"
BusinessShape = Literal["solo", "team"]


class TenantFacts(BaseModel):
    """The tenant-row fields that feed the effective config."""

    model_config = ConfigDict(frozen=True)

    tenant_id: uuid.UUID
    company_name: str
    timezone: str
    locale_default: str
    languages: list[str]
    business_shape: BusinessShape
    pack_key: str
    pack_version: int


class EffectiveConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant_id: uuid.UUID
    company_name: str
    timezone: str
    locale_default: str
    languages: list[str]
    business_shape: BusinessShape
    pack: VerticalPack
    settings: TenantSettingsModel
    policies: Policies
    config_version: str

    @property
    def agent_name(self) -> str:
        return self.settings.agent_name or self.pack.persona.name

    def job_value_cents(self, job_type: str) -> int:
        return self.settings.job_values_cents.get(job_type, self.pack.job_type(job_type).typical_value_cents)


class InvalidConfigError(ValueError):
    pass


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Dicts merge recursively; anything else (lists included) in `override` replaces `base`."""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


@lru_cache
def platform_defaults() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((CONFIG_DIR / "platform_defaults.yaml").read_text())
    return data


@lru_cache
def shape_presets() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((CONFIG_DIR / "business_shapes.yaml").read_text())
    return data


def config_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def build_effective_config(
    tenant: TenantFacts,
    pack_definition: dict[str, Any],
    tenant_settings: dict[str, Any] | None = None,
    tenant_policies: dict[str, Any] | None = None,
) -> EffectiveConfig:
    """Pure merge + validation. Raises InvalidConfigError with a readable message."""
    tenant_settings = tenant_settings or {}
    tenant_policies = tenant_policies or {}
    preset = shape_presets().get(tenant.business_shape)
    if preset is None:
        raise InvalidConfigError(f"unknown business shape {tenant.business_shape!r}")

    defaults = platform_defaults()
    settings = deep_merge(deep_merge(defaults["settings"], preset.get("settings", {})), tenant_settings)
    policies = deep_merge(deep_merge(defaults["policies"], preset.get("policies", {})), tenant_policies)

    overrides = settings.get("pack_overrides", {}) or {}
    bad = set(overrides) - PACK_OVERRIDABLE_KEYS
    if bad:
        raise InvalidConfigError(f"pack_overrides may not change: {sorted(bad)}")
    pack_def = deep_merge(pack_definition, overrides)
    if (pack_def.get("key"), pack_def.get("version")) != (tenant.pack_key, tenant.pack_version):
        raise InvalidConfigError(
            f"tenant pins {tenant.pack_key}/v{tenant.pack_version}, "
            f"got {pack_def.get('key')}/v{pack_def.get('version')}"
        )
    unknown_values = set(settings.get("job_values_cents", {})) - {
        j["code"] for j in pack_def.get("job_types", [])
    }
    if unknown_values:
        raise InvalidConfigError(f"job_values_cents for unknown job types: {sorted(unknown_values)}")

    version = config_hash(
        {
            "tenant": tenant.model_dump(mode="json"),
            "pack": pack_def,
            "settings": settings,
            "policies": policies,
        }
    )
    try:
        return EffectiveConfig(
            tenant_id=tenant.tenant_id,
            company_name=tenant.company_name,
            timezone=tenant.timezone,
            locale_default=tenant.locale_default,
            languages=tenant.languages,
            business_shape=tenant.business_shape,
            pack=parse_pack(pack_def),
            settings=TenantSettingsModel.model_validate(settings),
            policies=Policies.model_validate(policies),
            config_version=version,
        )
    except ValueError as exc:
        raise InvalidConfigError(str(exc)) from exc


class ConfigCache(Protocol):
    async def get(self, tenant_id: uuid.UUID) -> str | None: ...
    async def set(self, tenant_id: uuid.UUID, value: str, ttl_s: int) -> None: ...
    async def delete(self, tenant_id: uuid.UUID) -> None: ...


class MemoryConfigCache:
    def __init__(self) -> None:
        self.data: dict[uuid.UUID, str] = {}

    async def get(self, tenant_id: uuid.UUID) -> str | None:
        return self.data.get(tenant_id)

    async def set(self, tenant_id: uuid.UUID, value: str, ttl_s: int) -> None:
        self.data[tenant_id] = value

    async def delete(self, tenant_id: uuid.UUID) -> None:
        self.data.pop(tenant_id, None)


class RedisConfigCache:
    def __init__(self, url: str) -> None:
        from redis.asyncio import Redis

        self._redis = Redis.from_url(url, decode_responses=True)

    @staticmethod
    def _key(tenant_id: uuid.UUID) -> str:
        return f"effcfg:{tenant_id}"

    async def get(self, tenant_id: uuid.UUID) -> str | None:
        value = await self._redis.get(self._key(tenant_id))
        return value if isinstance(value, str) or value is None else value.decode()

    async def set(self, tenant_id: uuid.UUID, value: str, ttl_s: int) -> None:
        await self._redis.set(self._key(tenant_id), value, ex=ttl_s)

    async def delete(self, tenant_id: uuid.UUID) -> None:
        await self._redis.delete(self._key(tenant_id))
