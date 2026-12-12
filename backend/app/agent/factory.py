"""Build the LLM router from settings (BUILD_SPEC 8.5). Model ids and providers are configuration."""

from __future__ import annotations

from app.agent.llm.router import LLMRouter
from app.agent.llm.types import LLMClient
from app.settings import Settings


def provider(settings: Settings) -> str:
    if settings.LLM_PROVIDER:
        return settings.LLM_PROVIDER
    return "fake" if settings.USE_FAKES else "anthropic"


def build_router(settings: Settings) -> LLMRouter:
    if provider(settings) == "fake":
        from app.integrations.fakes.llm import ScriptedReceptionistLLM

        return LLMRouter(ScriptedReceptionistLLM(), None, settings.LLM_FIRST_TOKEN_TIMEOUT_MS / 1000)

    from app.agent.llm.anthropic_client import AnthropicLLM

    if settings.ANTHROPIC_API_KEY is None:
        raise RuntimeError("LLM_PROVIDER=anthropic needs ANTHROPIC_API_KEY (or set LLM_PROVIDER=fake)")
    primary: LLMClient = AnthropicLLM(
        api_key=settings.ANTHROPIC_API_KEY.get_secret_value(),
        model=settings.LLM_VOICE_MODEL,
        effort=settings.LLM_VOICE_EFFORT,
        thinking=settings.LLM_VOICE_THINKING,
        timeout_s=settings.LLM_REQUEST_TIMEOUT_S,
    )
    fallback: LLMClient | None = None
    if settings.LLM_FALLBACK_PROVIDER == "openai" and settings.OPENAI_API_KEY is not None:
        from app.agent.llm.openai_client import OpenAILLM

        fallback = OpenAILLM(
            api_key=settings.OPENAI_API_KEY.get_secret_value(),
            model=settings.LLM_FALLBACK_MODEL,
            timeout_s=settings.LLM_REQUEST_TIMEOUT_S,
        )
    return LLMRouter(primary, fallback, settings.LLM_FIRST_TOKEN_TIMEOUT_MS / 1000)
