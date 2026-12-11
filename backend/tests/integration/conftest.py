"""Real Postgres/Redis fixtures. Gated by DOORDESK_INTEGRATION=1 (CI sets it; `make test-integration`)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.settings import Settings

BACKEND = Path(__file__).resolve().parents[2]
ENABLED = bool(os.getenv("DOORDESK_INTEGRATION"))


def pytest_collection_modifyitems(config, items):
    if ENABLED:
        return
    skip = pytest.mark.skip(reason="set DOORDESK_INTEGRATION=1 (needs Postgres + Redis)")
    for item in items:
        if "integration" in str(item.fspath):
            item.add_marker(skip)


@pytest.fixture(scope="session")
def live_settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.fixture(scope="session", autouse=True)
def migrated_and_seeded(live_settings):
    """Apply migrations and demo seed once per session (subprocesses keep event loops separate)."""
    if not ENABLED:
        yield
        return
    env = {**os.environ}
    for cmd in (
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        [sys.executable, "-m", "app.core.seed"],
    ):
        subprocess.run(cmd, cwd=BACKEND, env=env, check=True, capture_output=True)
    yield


@pytest.fixture
async def app_engine(live_settings):
    engine = create_async_engine(live_settings.DATABASE_URL)
    yield engine
    await engine.dispose()


@pytest.fixture
async def admin_engine(live_settings):
    engine = create_async_engine(live_settings.DATABASE_ADMIN_URL)
    yield engine
    await engine.dispose()


@pytest.fixture
async def migrator_engine(live_settings):
    engine = create_async_engine(live_settings.DATABASE_MIGRATOR_URL)
    yield engine
    await engine.dispose()
