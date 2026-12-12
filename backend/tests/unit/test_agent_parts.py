"""Deterministic agent parts: triage net, language, guardrails, prompt, tool gating, FAQ, geo, factory."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml
from pydantic import SecretStr

from app.agent.factory import build_router, provider
from app.agent.guardrails import Guardrails, SentenceGate
from app.agent.language import detect_language
from app.agent.prompts.lines import LINES, line
from app.agent.prompts.system import build_system_prompt, context_note
from app.agent.session import Session
from app.agent.tools import TOOL_SPECS, allowed_tools, faq_matches
from app.agent.triage import keyword_triage, stricter
from app.cli import resolve_tenant
from app.core.config.packs import VerticalPack
from app.core.services.geo import check_service_area
from app.core.services.scheduling import window_label

PACK = VerticalPack.model_validate(
    yaml.safe_load((Path(__file__).resolve().parents[2] / "packs/garage_doors/v1.yaml").read_text())
)
RULES = [r.model_dump() for r in PACK.triage]


def ctx(**over):
    base = {
        "company_name": "Acme", "agent_name": "Ava", "persona_tone": "warm", "trade_name": PACK.trade_name.model_dump(),
        "languages": ["en", "es"], "timezone": "America/Chicago", "now_local": "2030-01-07 09:30",
        "weekday_local": "Monday", "open_now": True, "oncall_available": True, "job_types": PACK.job_codes,
        "job_type_labels": [{"code": j.code, "en": j.label.en, "es": j.label.es} for j in PACK.job_types],
        "greeting": {"en": "Hi", "es": "Hola"}, "trade_rules": PACK.trade_rules,
        "safety_advice": PACK.safety_advice.model_dump() if PACK.safety_advice else None,
        "forbidden_advice_patterns": PACK.forbidden_advice_patterns, "triage": RULES,
        "intake_required": PACK.intake.common_required, "intake_helpful": [h.model_dump() for h in PACK.intake.helpful],
        "faq": [{"key": f.key, "question": f.question.model_dump(), "answer": f.answer.model_dump()} for f in PACK.faq],
        "allow_booking": True, "quote_prices": False, "price_ranges": [], "urgent_after_hours": "transfer",
        "transfer_fallback": "urgent_callback", "config_version": "v1",
    }  # fmt: skip
    return {**base, **over}


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("My car is trapped in the garage", "safety"),
        ("mi carro está atrapado", "safety"),
        ("the spring just broke", "urgent"),
        ("La puerta no cierra", "urgent"),
        ("I can open it by hand, it's just noisy", "routine"),
        ("calling about your car's extended warranty", "routine"),
    ],
)
def test_keyword_triage(text, level):
    assert keyword_triage(text, RULES)[0] == level


def test_stricter_wins():
    assert stricter("urgent", "routine") == "urgent" and stricter("routine", "safety") == "safety"


def test_language_detection_and_explicit_switch():
    both = ["en", "es"]
    assert detect_language("Hola, mi puerta de garaje no cierra", None, both) == "es"
    assert detect_language("Can we do this in English please?", "es", both) == "en"
    assert detect_language("¿Puedo hablar en español?", "en", both) == "es"
    assert detect_language("ok", "es", both) == "es"
    assert detect_language("Hola, mi puerta de garaje no cierra", None, ["en"]) == "en"


def test_sentence_gate_replaces_prices_cards_and_diy_once():
    gate = SentenceGate(Guardrails.from_context(ctx(), "en"))
    out = gate.feed("Sure. A spring is about $300. Another is 250 dollars. Just loosen the torsion spring")
    out += gate.feed(" with a bar. Read me your card number. Please don't adjust the spring yourself. ")
    out += gate.flush()
    assert out[0] == "Sure."
    assert out.count(line("price_guard", "en")) == 1
    assert line("diy_guard", "en") in out and line("card_guard", "en") in out
    assert "Please don't adjust the spring yourself." in out  # negated advice is fine
    assert "$" not in gate.said
    assert set(gate.guard.hits) == {"price", "diy", "card"}


def test_prices_allowed_when_tenant_quotes():
    gate = SentenceGate(Guardrails.from_context(ctx(quote_prices=True), "es"))
    assert gate.feed("Cuesta unos $300. ") == ["Cuesta unos $300."]


def test_lines_exist_in_both_languages():
    assert all(set(v) == {"en", "es"} for v in LINES.values())
    assert line("llm_down", "fr") == LINES["llm_down"]["en"]


def test_system_prompt_is_built_from_pack_and_policy():
    p = build_system_prompt(ctx(), "voice")
    assert "- broken_spring: Broken spring replacement / Cambio de resorte roto" in p
    assert "Never state prices" in p and "phone call" in p and "transfer to the on-call" in p
    priced = build_system_prompt(
        ctx(quote_prices=True, price_ranges=[{"job_type": "tune_up", "min_cents": 1, "max_cents": 2}],
            allow_booking=False, urgent_after_hours="urgent_callback"),
        "sms",
    )  # fmt: skip
    assert "price ranges" in priced and "does not take bookings" in priced and "urgent callback" in priced
    note = context_note(
        ctx(open_now=False), "+15550001111", {"found": True, "name": "Maria", "upcoming_jobs": []}
    )
    assert "after hours" in note and "+15550001111" in note and "Known customer: Maria" in note


def _session(**over) -> Session:
    return Session(
        conversation_id="c", tenant_id="t", channel="voice", ctx=ctx(**over.pop("ctx", {})), **over
    )


def test_tool_gating_follows_state():
    names = lambda s: {t.name for t in allowed_tools(s)}  # noqa: E731
    base = names(_session())
    assert "check_availability" in base and "create_booking" not in base and "transfer_to_oncall" not in base
    assert "create_booking" in names(_session(offered={"2030-01-07T18:00:00+00:00": "tok"}))
    assert "transfer_to_oncall" in names(_session(triage_level="urgent"))
    assert "check_availability" not in names(_session(triage_level="safety"))
    assert "check_availability" not in names(_session(ctx={"allow_booking": False}))
    after = _session(triage_level="urgent", ctx={"open_now": False, "urgent_after_hours": "urgent_callback"})
    assert "check_availability" not in names(after)
    known = _session(known={"found": True, "upcoming_jobs": [{"job_id": "j"}]})
    assert "cancel_booking" in names(known)
    assert set(TOOL_SPECS) >= {"create_booking", "end_call", "answer_faq"}


def test_faq_retrieval():
    answers = faq_matches(ctx(), "Do you work on Genie openers, and is there a warranty?", "en")
    joined = " ".join(a["answer"] for a in answers)
    assert len(answers) == 2 and "warranty" in joined and "Genie" in joined
    assert faq_matches(ctx(), "¿Ofrecen garantía?", "es")[0]["answer"].startswith("Sí")
    assert faq_matches(ctx(), "zzz", "en") == []


def test_service_area_rules():
    area = {"zips": ["62701"], "cities": ["Springfield"]}
    assert check_service_area(area, None, {"line1": "1 A St", "postal_code": "62701"}).in_area is True
    assert check_service_area(area, None, {"line1": "1 A St", "postal_code": "99999"}).in_area is False
    assert check_service_area({}, {"city": "Springfield"}, {"line1": "x", "city": "springfield"}).in_area
    assert (
        check_service_area({}, {"city": "Springfield"}, {"line1": "x", "city": "Capital City"}).in_area
        is False
    )
    assert check_service_area({}, None, {"line1": "x"}).in_area is None


def test_window_label_spanish():
    tz = ZoneInfo("America/Chicago")
    start = datetime(2030, 1, 7, 14, 0, tzinfo=UTC)
    assert window_label(start, start.replace(hour=16), tz, "es") == "lunes 7 de enero, de 08:00 a 10:00"
    assert window_label(start, start.replace(hour=16), tz) == "Monday January 7, 8 AM to 10 AM"


def test_factory_picks_provider(settings):
    assert provider(settings) == "fake"
    assert build_router(settings).primary.name == "fake"
    real = settings.model_copy(update={"LLM_PROVIDER": "anthropic"})
    with pytest.raises(RuntimeError):
        build_router(real)
    keyed = real.model_copy(update={"ANTHROPIC_API_KEY": SecretStr("k"), "OPENAI_API_KEY": SecretStr("o")})
    r = build_router(keyed)
    assert r.primary.name == "anthropic" and r.fallback is not None and r.fallback.name == "openai"
    assert r.model == keyed.LLM_VOICE_MODEL


def test_cli_resolves_demo_tenants():
    assert str(resolve_tenant("acme")) == "3a3d5364-8791-51d0-8bf7-4b764661fb93"
    assert str(resolve_tenant("3a3d5364-8791-51d0-8bf7-4b764661fb93")).startswith("3a3d")
    with pytest.raises(SystemExit):
        resolve_tenant("nope")
