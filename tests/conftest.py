import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent))

from receptionist.core.api import create_app  # noqa: E402
from receptionist.core.seed import seed  # noqa: E402


@pytest.fixture
async def http(tmp_path):
    app = create_app(f"sqlite:///{tmp_path}/test.db")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://core") as c:
        yield c


@pytest.fixture
async def tenant(http):
    return await seed(http)
