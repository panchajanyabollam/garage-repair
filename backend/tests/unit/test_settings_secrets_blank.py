"""An empty env var means "not configured" (CI passes undefined secrets as "")."""

from __future__ import annotations

from app.agent.factory import build_router
from app.settings import Settings


def test_blank_secret_is_none(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    s = Settings(_env_file=None, LLM_PROVIDER="anthropic", LLM_FALLBACK_PROVIDER="openai")  # type: ignore[call-arg]
    assert s.OPENAI_API_KEY is None
    router = build_router(s)  # no OpenAI client is built without a key
    assert router.fallback is None
