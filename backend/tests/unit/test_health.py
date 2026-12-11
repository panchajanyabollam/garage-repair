from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from app.main_api import create_app
from app.observability.health import run_checks


async def _ok() -> None:
    return None


async def _down() -> None:
    raise ConnectionError("refused")


async def _slow() -> None:
    await asyncio.sleep(5)


def test_healthz_never_checks_dependencies(settings):
    app = create_app(settings, health_checks={"postgres": _down})
    with TestClient(app) as client:
        r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_readyz_ok_when_all_checks_pass(settings):
    app = create_app(settings, health_checks={"postgres": _ok, "redis": _ok})
    with TestClient(app) as client:
        r = client.get("/readyz")
    assert r.status_code == 200
    assert r.json()["checks"]["postgres"]["ok"] is True


def test_readyz_503_when_a_dependency_is_down(settings):
    app = create_app(settings, health_checks={"postgres": _ok, "redis": _down})
    with TestClient(app) as client:
        r = client.get("/readyz")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "degraded"
    assert "ConnectionError" in body["checks"]["redis"]["error"]


def test_request_id_is_echoed(settings):
    app = create_app(settings, health_checks={})
    with TestClient(app) as client:
        r = client.get("/healthz", headers={"x-request-id": "abc123"})
    assert r.headers["x-request-id"] == "abc123"


async def test_check_timeout_is_reported():
    [result] = await run_checks({"slow": _slow}, timeout_s=0.05)
    assert not result.ok
    assert "TimeoutError" in (result.error or "")
