"""Core E2E (BUILD_SPEC 18.4): real Postgres, every vendor faked. Gated like the integration tests."""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from tests.conversations.conftest import ENABLED, app_engine, live_settings, migrated_and_seeded  # noqa: F401


def pytest_collection_modifyitems(config, items):
    if ENABLED:
        return
    skip = pytest.mark.skip(reason="set DOORDESK_INTEGRATION=1 (needs Postgres)")
    for item in items:
        if "e2e" in str(item.fspath):
            item.add_marker(skip)


@pytest.fixture
async def admin_engine(live_settings):  # noqa: F811
    engine = create_async_engine(live_settings.DATABASE_ADMIN_URL)
    yield engine
    await engine.dispose()
