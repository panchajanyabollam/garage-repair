"""Runtime configuration.

Everything that differs between "laptop" and "GPU box" lives here and is read
from environment variables. A profile file (profiles/<name>.env) supplies
defaults; a local .env and real environment variables override it. The code
never branches on the profile name: it only reads these settings.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


def _env_files() -> tuple[Path, ...]:
    profile = os.getenv("PROFILE", "laptop")
    files = [ROOT / "profiles" / f"{profile}.env", ROOT / ".env"]
    return tuple(f for f in files if f.exists())


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_env_files(), extra="ignore")

    profile: str = "laptop"

    # --- LLM (any OpenAI-compatible endpoint: Ollama, vLLM, llama.cpp, ...) ---
    llm_base_url: str = "http://localhost:11434/v1"
    llm_api_key: str = "ollama"
    llm_model: str = "qwen3:4b"
    llm_temperature: float = 0.3
    # Extra provider-specific request fields, as JSON. Used to switch off Qwen3
    # "thinking" (slow hidden reasoning): Ollama wants {"reasoning_effort": "none"},
    # vLLM wants {"chat_template_kwargs": {"enable_thinking": false}}. Leave {} for
    # models that don't think (e.g. llama3.2), since Ollama may reject the field.
    llm_extra_body: dict = {}
    llm_timeout_s: float = 120.0
    llm_max_tool_rounds: int = 6

    # --- Speech (voice mode only) ---
    stt_model: str = "small"
    stt_device: str = "cpu"
    stt_compute_type: str = "int8"
    tts_engine: str = "kokoro"  # kokoro | piper
    tts_voice: str = "af_heart"

    # --- Core / data ---
    database_url: str = "sqlite:///./receptionist.db"
    core_url: str = ""  # empty = call the core API in-process
    packs_dir: Path = ROOT / "packs"
    default_tenant: str = "acme-garage"

    # --- Telephony ---
    public_url: str = ""
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""

    # --- Retell ---
    retell_api_key: str = ""  # optional; for future signature verification



@lru_cache
def get_settings() -> Settings:
    return Settings()
