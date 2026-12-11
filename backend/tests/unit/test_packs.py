from __future__ import annotations

import copy

import pytest
import yaml
from pydantic import ValidationError

from app.core.config.packs import available_packs, load_pack_file, pack_path, parse_pack


@pytest.fixture
def raw():
    return yaml.safe_load(pack_path("garage_doors", 1).read_text())


def test_garage_doors_v1_validates():
    pack = load_pack_file("garage_doors", 1)
    assert pack.key == "garage_doors" and pack.version == 1
    assert "broken_spring" in pack.job_codes
    assert pack.greeting.es and pack.greeting.en
    assert len(pack.test_conversations) >= 18  # prototype's 3 + spec 18.3 set
    assert ("garage_doors", 1) in available_packs()


def test_every_job_type_is_bilingual_and_priced():
    for jt in load_pack_file("garage_doors", 1).job_types:
        assert jt.label.en and jt.label.es
        assert jt.default_duration_min > 0 and jt.typical_value_cents > 0


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("my car is trapped inside", "safety"),
        ("mi carro está atrapado", "safety"),
        ("the spring broke and the door won't close", "urgent"),
        ("se rompió el resorte", "urgent"),
        ("my opener is a bit noisy", None),
    ],
)
def test_keyword_triage_net(text, level):
    hit = load_pack_file("garage_doors", 1).triage_text(text)
    assert (hit[0] if hit else None) == level


def test_safety_beats_urgent_when_both_match():
    level, _, _ = load_pack_file("garage_doors", 1).triage_text("spring snapped and my car is trapped")
    assert level == "safety"


def test_attributes_schema_falls_back_to_default():
    pack = load_pack_file("garage_doors", 1)
    assert "opener_age_years" in pack.attributes_schema("opener_repair")["properties"]
    assert pack.attributes_schema("tune_up") == pack.intake.schemas["default"]


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["job_types"].append(copy.deepcopy(d["job_types"][0])), "duplicate job_types"),
        (lambda d: d["triage"].pop(0), "triage must define"),
        (lambda d: d["triage"][0]["keywords"].update(es=[]), "needs keywords"),
        (lambda d: d["greeting"].pop("es"), "es"),
        (lambda d: d["intake"]["schemas"].update(nope={"type": "object"}), "unknown job types"),
        (lambda d: d["intake"]["schemas"].update(default={"type": "not-a-type"}), "not a valid JSON schema"),
        (
            lambda d: d["catalog"].append(
                {"job_type": "zzz", "label": {"en": "a", "es": "b"}, "min_cents": 1, "max_cents": 2}
            ),
            "unknown job types",
        ),
        (lambda d: d["catalog"][0].update(min_cents=10, max_cents=1), "max_cents < min_cents"),
        (lambda d: d["test_conversations"][0]["expect"].update(tool="launch_rocket"), "unknown agent tool"),
        (lambda d: d.update(surprise=True), "Extra inputs"),
    ],
)
def test_invalid_packs_are_rejected(raw, mutate, message):
    mutate(raw)
    with pytest.raises(ValidationError, match=message):
        parse_pack(raw)
