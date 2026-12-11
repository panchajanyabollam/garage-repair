"""`python -m app.cli clerk-check`: read-only check of the Clerk keys (CI job, push tagged [clerk-check]).

1. The publishable key names a Frontend API; its JWKS (what we verify session tokens with) is reachable.
2. The secret key works against Clerk's Backend API and belongs to the same instance (same signing keys).
3. Organizations are enabled (signup needs them: one Clerk organization = one DoorDesk company).
Creates nothing. Prints no key material.
"""

from __future__ import annotations

import httpx

from app.core.auth.clerk import frontend_api_url
from app.settings import Settings

BACKEND_API = "https://api.clerk.com/v1"


async def check(settings: Settings, client: httpx.AsyncClient | None = None) -> list[str]:
    """Returns problems found (empty = all good). Prints progress."""
    problems: list[str] = []
    pk, sk = settings.CLERK_PUBLISHABLE_KEY, settings.CLERK_SECRET_KEY
    if not pk or not sk:
        return ["CLERK_PUBLISHABLE_KEY and CLERK_SECRET_KEY are both needed"]
    issuer = settings.CLERK_ISSUER or frontend_api_url(pk)
    if not issuer:
        return ["CLERK_PUBLISHABLE_KEY doesn't look like a Clerk publishable key (pk_test_/pk_live_)"]
    secret = sk.get_secret_value()
    if pk.startswith("pk_test_") != secret.startswith("sk_test_"):
        problems.append("publishable and secret keys are from different environments (test vs live)")
    print(f"instance: {'development' if pk.startswith('pk_test_') else 'production'}")
    own = client is None
    http = client or httpx.AsyncClient(timeout=15.0)
    try:
        r = await http.get(f"{issuer}/.well-known/jwks.json")
        front = {k["kid"] for k in r.json().get("keys", [])} if r.status_code == 200 else set()
        print(f"frontend JWKS: HTTP {r.status_code}, {len(front)} key(s)")
        if not front:
            problems.append("could not read signing keys from the Frontend API named by the publishable key")
        auth = {"Authorization": f"Bearer {secret}"}
        r = await http.get(f"{BACKEND_API}/jwks", headers=auth)
        print(f"backend API with secret key: HTTP {r.status_code}")
        if r.status_code != 200:
            problems.append(f"secret key rejected by Clerk's Backend API (HTTP {r.status_code})")
        else:
            back = {k["kid"] for k in r.json().get("keys", [])}
            if front and not front & back:
                problems.append("secret key and publishable key belong to different Clerk applications")
            else:
                print("keys belong to the same Clerk application")
        r = await http.get(f"{BACKEND_API}/organizations", params={"limit": 1}, headers=auth)
        print(f"organizations: HTTP {r.status_code}")
        if r.status_code != 200:
            problems.append(
                "Organizations look disabled: turn them on in the Clerk dashboard (Organizations)"
            )
    finally:
        if own:
            await http.aclose()
    return problems
