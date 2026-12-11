"""Vertical packs: trade knowledge as validated data (see packs/*.yaml)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

from .config import get_settings

TriageLevel = Literal["safety", "urgent", "routine"]


class JobType(BaseModel):
    code: str
    label: str
    label_es: str = ""


class TriageRule(BaseModel):
    level: TriageLevel
    reason: str
    keywords: dict[str, list[str]]


class Intake(BaseModel):
    required: list[str]
    helpful: list[str] = []


class Persona(BaseModel):
    name: str
    tone: str


class TestConversation(BaseModel):
    name: str
    caller_phone: str
    turns: list[str]
    expect: dict


class VerticalPack(BaseModel):
    key: str
    version: int
    trade_name: str
    job_types: list[JobType]
    triage: list[TriageRule]
    intake: Intake
    persona: Persona
    greeting: dict[str, str]
    trade_rules: list[str] = []
    test_conversations: list[TestConversation] = []

    @property
    def job_codes(self) -> list[str]:
        return [j.code for j in self.job_types]

    def triage_text(self, text: str) -> tuple[TriageLevel, str, list[str]] | None:
        """Keyword pre-triage. Returns (level, reason, matched) or None.

        The LLM makes the final call; this is a deterministic safety net that
        small models get as a hint, so a trapped car is never treated as routine.
        """
        low = text.lower()
        for rule in self.triage:
            hits = [k for words in rule.keywords.values() for k in words if k in low]
            if hits:
                return rule.level, rule.reason, hits
        return None


@lru_cache
def load_pack(key: str, packs_dir: Path | None = None) -> VerticalPack:
    d = packs_dir or get_settings().packs_dir
    data = yaml.safe_load((Path(d) / f"{key}.yaml").read_text(encoding="utf-8"))
    return VerticalPack.model_validate(data)
