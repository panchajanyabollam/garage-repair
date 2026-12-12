from __future__ import annotations

from pathlib import Path

from app.settings import Settings, StaffSmsProvider

ROOT = Path(__file__).resolve().parents[3]


def test_defaults_run_with_fakes_and_no_secrets(settings):
    assert settings.USE_FAKES is True
    assert settings.RETELL_API_KEY is None
    assert settings.STAFF_SMS_PROVIDER is StaffSmsProvider.aws


def test_model_ids_are_configurable(monkeypatch):
    monkeypatch.setenv("LLM_VOICE_MODEL", "some-other-model")
    assert Settings(_env_file=None).LLM_VOICE_MODEL == "some-other-model"  # type: ignore[call-arg]


def test_env_example_covers_every_setting():
    """Ground rule 7: `.env.example` lists every variable the app reads."""
    example = (ROOT / ".env.example").read_text()
    declared = {line.split("=", 1)[0].strip() for line in example.splitlines() if "=" in line}
    declared = {d for d in declared if d and not d.startswith("#")}
    missing = set(Settings.model_fields) - declared
    assert not missing, f".env.example is missing: {sorted(missing)}"


def test_secrets_are_not_rendered_in_repr(monkeypatch):
    monkeypatch.setenv("RETELL_API_KEY", "key_live_abc")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert "key_live_abc" not in repr(s)
