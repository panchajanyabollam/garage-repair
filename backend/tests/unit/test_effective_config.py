from __future__ import annotations

import uuid

import pytest
import yaml

from app.core.config.effective import (
    InvalidConfigError,
    TenantFacts,
    build_effective_config,
    deep_merge,
)
from app.core.config.packs import pack_path

PACK = yaml.safe_load(pack_path("garage_doors", 1).read_text())


def facts(shape="team", **kw):
    base = dict(
        tenant_id=uuid.UUID(int=1),
        company_name="Acme",
        timezone="America/Chicago",
        locale_default="en",
        languages=["en", "es"],
        business_shape=shape,
        pack_key="garage_doors",
        pack_version=1,
    )
    return TenantFacts(**{**base, **kw})


def test_deep_merge_dicts_recurse_lists_replace():
    assert deep_merge({"a": {"b": 1, "c": [1, 2]}, "d": 1}, {"a": {"c": [3]}, "e": 2}) == {
        "a": {"b": 1, "c": [3]},
        "d": 1,
        "e": 2,
    }


def test_team_preset():
    cfg = build_effective_config(facts("team"), PACK)
    assert cfg.policies.transfer_policy.ring_sequence == ["oncall", "owner"]
    assert cfg.policies.transfer_policy.fallback == "urgent_callback"
    assert cfg.policies.calendar_policy.per_technician_calendars is True
    assert cfg.policies.view_policy.layout == "office_and_tech"
    assert cfg.agent_name == "Ava"


def test_solo_preset():
    cfg = build_effective_config(facts("solo"), PACK)
    assert cfg.policies.transfer_policy.ring_sequence == ["owner"]
    assert cfg.policies.transfer_policy.fallback == "urgent_sms"
    assert cfg.policies.calendar_policy.travel_buffer_min == 30
    assert cfg.policies.notify_policy.call_summary == ["email", "sms"]
    assert cfg.policies.view_policy.layout == "combined_mobile"


def test_tenant_overrides_win_over_preset_and_defaults():
    cfg = build_effective_config(
        facts("solo"),
        PACK,
        tenant_settings={
            "agent_name": "Sam's assistant",
            "scheduling": {"crew_capacity": 3},
            "job_values_cents": {"broken_spring": 40000},
        },
        tenant_policies={"transfer_policy": {"ring_timeout_s": 30}},
    )
    assert cfg.agent_name == "Sam's assistant"
    assert cfg.settings.scheduling.crew_capacity == 3
    assert cfg.settings.scheduling.lead_time_min == 60  # untouched default survives
    assert cfg.policies.transfer_policy.ring_timeout_s == 30
    assert cfg.policies.transfer_policy.ring_sequence == ["owner"]  # preset survives
    assert cfg.job_value_cents("broken_spring") == 40000
    assert cfg.job_value_cents("tune_up") == 12000  # pack default


def test_pack_overrides_limited_to_tenant_facing_text():
    cfg = build_effective_config(
        facts(), PACK, tenant_settings={"pack_overrides": {"persona": {"name": "Joy", "tone": "upbeat"}}}
    )
    assert cfg.agent_name == "Joy"
    with pytest.raises(InvalidConfigError, match="may not change"):
        build_effective_config(facts(), PACK, tenant_settings={"pack_overrides": {"triage": []}})


def test_version_is_stable_and_changes_with_any_input():
    a = build_effective_config(facts(), PACK).config_version
    assert a == build_effective_config(facts(), PACK).config_version
    assert a != build_effective_config(facts("solo"), PACK).config_version
    assert (
        a
        != build_effective_config(
            facts(), PACK, tenant_policies={"booking_policy": {"max_days_ahead": 7}}
        ).config_version
    )
    assert a != build_effective_config(facts(company_name="Other"), PACK).config_version


@pytest.mark.parametrize(
    ("settings", "policies", "match"),
    [
        ({}, {"transfer_policy": {"fallback": "carrier_pigeon"}}, "fallback"),
        ({}, {"answer_policy": {"languages": []}}, "languages"),
        ({"scheduling": {"crew_capacity": 0}}, {}, "crew_capacity"),
        ({"job_values_cents": {"nope": 1}}, {}, "unknown job types"),
        ({"unknown_key": 1}, {}, "unknown_key"),
    ],
)
def test_invalid_overrides_rejected(settings, policies, match):
    with pytest.raises(InvalidConfigError, match=match):
        build_effective_config(facts(), PACK, tenant_settings=settings, tenant_policies=policies)


def test_pack_pin_mismatch_rejected():
    with pytest.raises(InvalidConfigError, match="pins"):
        build_effective_config(facts(pack_version=2), PACK)


def test_unknown_shape_rejected():
    with pytest.raises(Exception, match="shape"):
        build_effective_config(facts(shape="franchise"), PACK)
