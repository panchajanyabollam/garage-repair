"""Vertical pack schema and loader (spec 7.2). All trade knowledge is data validated by this model.

A new trade is a new `packs/<key>/v<N>.yaml` plus passing conversation tests. No code change.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TriageLevel = Literal["safety", "urgent", "routine"]
Lang = Literal["en", "es"]
CrmProvider = Literal["jobber", "housecall_pro", "servicetitan"]
AGENT_TOOLS = {
    "check_availability",
    "create_booking",
    "schedule_callback",
    "transfer_to_oncall",
    "end_call",
    "lookup_contact",
    "cancel_booking",
    "reschedule_booking",
    "answer_faq",
    "check_service_area",
    "take_message",
    "send_sms_confirmation",
    "classify_triage",
}
REQUIRED_LANGS: tuple[Lang, ...] = ("en", "es")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Localized(_Strict):
    """Text in every supported language."""

    en: str
    es: str


class JobType(_Strict):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    label: Localized
    default_duration_min: int = Field(gt=0, le=8 * 60)
    typical_value_cents: int = Field(ge=0)
    skills_required: list[str] = []
    crm_mappings: dict[CrmProvider, str] = {}


class TriageRule(_Strict):
    level: TriageLevel
    reason: str
    keywords: dict[Lang, list[str]]
    llm_criteria: str

    def matches(self, text: str) -> list[str]:
        low = text.lower()
        return [k for words in self.keywords.values() for k in words if k.lower() in low]


class Intake(_Strict):
    """`common_required`: fields needed for any booking/callback.
    `schemas`: JSON Schema (2020-12) of job `attributes` per job type; `default` applies when a type has none.
    `helpful`: questions worth asking if the caller has time."""

    common_required: list[str]
    helpful: list[Localized] = []
    schemas: dict[str, dict[str, Any]]

    @field_validator("schemas")
    @classmethod
    def _valid_json_schemas(cls, v: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        if "default" not in v:
            raise ValueError("intake.schemas needs a 'default' schema")
        for name, schema in v.items():
            try:
                Draft202012Validator.check_schema(schema)
            except SchemaError as exc:
                raise ValueError(f"intake.schemas.{name} is not a valid JSON schema: {exc.message}") from exc
        return v


class Persona(_Strict):
    name: str
    tone: str


class FaqItem(_Strict):
    key: str
    question: Localized
    answer: Localized


class CatalogItem(_Strict):
    job_type: str
    label: Localized
    min_cents: int = Field(ge=0)
    max_cents: int = Field(ge=0)

    @model_validator(mode="after")
    def _range(self) -> CatalogItem:
        if self.max_cents < self.min_cents:
            raise ValueError(f"catalog {self.job_type}: max_cents < min_cents")
        return self


class TestExpectation(_Strict):
    tool: str | None = None
    urgency: TriageLevel | None = None
    language: Lang | None = None
    forbidden: list[str] = []

    @field_validator("tool")
    @classmethod
    def _known_tool(cls, v: str | None) -> str | None:
        if v is not None and v not in AGENT_TOOLS:
            raise ValueError(f"unknown agent tool {v!r}")
        return v


class TestConversation(_Strict):
    __test__ = False  # not a pytest class
    name: str
    channel: Literal["voice", "chat", "sms", "lead"] = "voice"
    caller_phone: str
    # Simulated clock: a weekday morning inside business hours, or late evening.
    when: Literal["in_hours", "after_hours"] = "in_hours"
    # State to create before the conversation starts.
    given: list[Literal["existing_booking"]] = []
    turns: list[str] = Field(min_length=1)
    expect: TestExpectation


class VerticalPack(_Strict):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    version: int = Field(ge=1)
    trade_name: Localized
    job_types: list[JobType] = Field(min_length=1)
    triage: list[TriageRule]
    intake: Intake
    persona: Persona
    greeting: Localized
    trade_rules: list[str] = []
    # Said right after announcing an emergency transfer (BUILD_SPEC 8.3 step 3).
    safety_advice: Localized | None = None
    # Regexes (case-insensitive) for advice the agent must never give, e.g. DIY spring work (8.6).
    forbidden_advice_patterns: list[str] = []

    @field_validator("forbidden_advice_patterns")
    @classmethod
    def _patterns_compile(cls, v: list[str]) -> list[str]:
        for pattern in v:
            re.compile(pattern)
        return v

    faq: list[FaqItem] = []
    catalog: list[CatalogItem] = []
    followup_templates: dict[str, Localized] = {}
    review_templates: dict[str, Localized] = {}
    report_labels: dict[str, Localized] = {}
    service_location: Literal["at_customer", "at_shop"] = "at_customer"
    test_conversations: list[TestConversation] = []

    @model_validator(mode="after")
    def _consistency(self) -> VerticalPack:
        codes = [j.code for j in self.job_types]
        if len(codes) != len(set(codes)):
            raise ValueError("duplicate job_types codes")
        levels = {r.level for r in self.triage}
        if levels != {"safety", "urgent", "routine"}:
            raise ValueError(f"triage must define safety, urgent and routine (got {sorted(levels)})")
        for rule in self.triage:
            if rule.level != "routine" and not all(rule.keywords.get(lang) for lang in REQUIRED_LANGS):
                raise ValueError(f"triage {rule.level} needs keywords in {REQUIRED_LANGS}")
        unknown = set(self.intake.schemas) - set(codes) - {"default"}
        if unknown:
            raise ValueError(f"intake.schemas for unknown job types: {sorted(unknown)}")
        bad_catalog = {c.job_type for c in self.catalog} - set(codes)
        if bad_catalog:
            raise ValueError(f"catalog references unknown job types: {sorted(bad_catalog)}")
        names = [t.name for t in self.test_conversations]
        if len(names) != len(set(names)):
            raise ValueError("duplicate test_conversations names")
        keys = [f.key for f in self.faq]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate faq keys")
        return self

    @property
    def job_codes(self) -> list[str]:
        return [j.code for j in self.job_types]

    def job_type(self, code: str) -> JobType:
        return next(j for j in self.job_types if j.code == code)

    def attributes_schema(self, job_type: str) -> dict[str, Any]:
        return self.intake.schemas.get(job_type, self.intake.schemas["default"])

    def triage_text(self, text: str) -> tuple[TriageLevel, str, list[str]] | None:
        """Deterministic keyword safety net, most severe level first. The LLM makes the final call."""
        order = {"safety": 0, "urgent": 1, "routine": 2}
        for rule in sorted(self.triage, key=lambda r: order[r.level]):
            hits = rule.matches(text)
            if hits:
                return rule.level, rule.reason, hits
        return None


def packs_root(packs_dir: str | Path | None = None) -> Path:
    if packs_dir is not None:
        return Path(packs_dir)
    from app.settings import get_settings

    root = Path(get_settings().PACKS_DIR)
    return root if root.is_absolute() else Path(__file__).resolve().parents[3] / root


def pack_path(key: str, version: int, packs_dir: str | Path | None = None) -> Path:
    return packs_root(packs_dir) / key / f"v{version}.yaml"


def parse_pack(definition: dict[str, Any]) -> VerticalPack:
    return VerticalPack.model_validate(definition)


@lru_cache(maxsize=32)
def load_pack_file(key: str, version: int, packs_dir: str | None = None) -> VerticalPack:
    data = yaml.safe_load(pack_path(key, version, packs_dir).read_text(encoding="utf-8"))
    pack = parse_pack(data)
    if (pack.key, pack.version) != (key, version):
        raise ValueError(f"pack file {key}/v{version} declares {pack.key}/v{pack.version}")
    return pack


def available_packs(packs_dir: str | Path | None = None) -> list[tuple[str, int]]:
    out = []
    for f in sorted(packs_root(packs_dir).glob("*/v*.yaml")):
        out.append((f.parent.name, int(f.stem[1:])))
    return out
