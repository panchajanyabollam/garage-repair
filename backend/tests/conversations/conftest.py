"""Conversation suite (BUILD_SPEC 18.3): scripted callers through the real agent graph and core API.

Runs against real Postgres (RLS on) with an in-process core API and the scripted fake LLM, so it needs
DOORDESK_INTEGRATION=1 like the integration tests. Nightly, the same scripts run against the real model.
"""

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
    skip = pytest.mark.skip(reason="set DOORDESK_INTEGRATION=1 (needs Postgres)")
    for item in items:
        if "conversations" in str(item.fspath):
            item.add_marker(skip)


@pytest.fixture(scope="session")
def live_settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.fixture(scope="session", autouse=True)
def migrated_and_seeded():
    if not ENABLED:
        yield
        return
    for cmd in (
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        [sys.executable, "-m", "app.core.seed"],
    ):
        subprocess.run(cmd, cwd=BACKEND, env={**os.environ}, check=True, capture_output=True)
    yield


@pytest.fixture
async def app_engine(live_settings):
    engine = create_async_engine(live_settings.DATABASE_URL)
    yield engine
    await engine.dispose()
