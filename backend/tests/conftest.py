from __future__ import annotations

import pytest

from app.settings import Env, Settings


@pytest.fixture
def settings() -> Settings:
    return Settings(ENV=Env.test, LOG_JSON=True, USE_FAKES=True, _env_file=None)  # type: ignore[call-arg]
