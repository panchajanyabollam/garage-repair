from __future__ import annotations

import base64

import httpx
from pydantic import SecretStr

from app.core.auth.clerk_check import check
from app.settings import Settings

PK = "pk_test_" + base64.b64encode(b"brave-fox-7.clerk.accounts.dev$").decode()


def client(back_kids: list[str], orgs_status: int = 200, secret_status: int = 200) -> httpx.AsyncClient:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "brave-fox-7.clerk.accounts.dev":
            return httpx.Response(200, json={"keys": [{"kid": "ins_1"}]})
        if req.url.path == "/v1/jwks":
            return httpx.Response(secret_status, json={"keys": [{"kid": k} for k in back_kids]})
        return httpx.Response(orgs_status, json={"data": []})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def settings(sk: str = "sk_test_x") -> Settings:
    return Settings(_env_file=None, CLERK_PUBLISHABLE_KEY=PK, CLERK_SECRET_KEY=SecretStr(sk))  # type: ignore[call-arg]


async def test_good_keys():
    assert await check(settings(), client(["ins_1"])) == []


async def test_problems_are_named():
    assert "different Clerk applications" in (await check(settings(), client(["ins_2"])))[0]
    assert "rejected" in (await check(settings(), client([], secret_status=401)))[0]
    assert "Organizations" in (await check(settings(), client(["ins_1"], orgs_status=403)))[0]
    assert "environments" in (await check(settings("sk_live_x"), client(["ins_1"])))[0]
    assert "both needed" in (await check(Settings(_env_file=None), client([])))[0]  # type: ignore[call-arg]
