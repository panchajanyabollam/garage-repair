from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from app.core.auth.tenant_context import dev_header_resolver
from app.core.config.effective import MemoryConfigCache
from app.core.db.ids import uuid7
from app.main_api import create_app
from app.settings import Env, Settings


def test_uuid7_is_time_ordered_and_versioned():
    ids = [uuid7() for _ in range(50)]
    assert all(i.version == 7 for i in ids)
    stamps = [i.int >> 80 for i in ids]
    assert stamps == sorted(stamps)  # millisecond prefix never goes backwards
    assert len(set(ids)) == 50


def _client(settings):
    app = create_app(settings, health_checks={}, config_cache=MemoryConfigCache())
    return TestClient(app)


def test_no_tenant_is_401(settings):
    with _client(settings) as c:
        assert c.get("/v1/tenants/me").status_code == 401


def test_bad_tenant_header_is_400(settings):
    with _client(settings) as c:
        assert c.get("/v1/tenants/me", headers={"x-tenant-id": "not-a-uuid"}).status_code == 400


async def test_dev_header_resolver_is_off_when_deployed():
    class Req:
        def __init__(self) -> None:
            self.headers = {"x-tenant-id": str(uuid.uuid4())}

    staging = Settings(ENV=Env.staging, SERVICE_TOKEN_SECRET="s" * 40, _env_file=None)  # type: ignore[call-arg]
    local = Settings(ENV=Env.local, _env_file=None)  # type: ignore[call-arg]
    assert await dev_header_resolver(staging)(Req()) is None  # type: ignore[arg-type]
    assert await dev_header_resolver(local)(Req()) is not None  # type: ignore[arg-type]
