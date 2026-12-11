"""Service tokens: short-lived, tenant-scoped, HMAC-signed JWTs for the agent and workers (spec 6).

Claims: `tid` (tenant id), `sub` (caller, e.g. "agent:call_abc" or "worker:notifier"), `scp` (scopes),
`iat`, `exp`, `aud` = "doordesk-core".
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

import jwt
from fastapi import HTTPException, Request

from app.core.auth.tenant_context import TenantResolver
from app.settings import Settings

AUDIENCE = "doordesk-core"
ALGORITHM = "HS256"
SCOPES = frozenset({"agent", "worker"})


@dataclass(frozen=True)
class ServiceIdentity:
    tenant_id: uuid.UUID
    subject: str
    scopes: frozenset[str]


def issue_service_token(
    settings: Settings, tenant_id: uuid.UUID, subject: str, scopes: set[str], ttl_s: int | None = None
) -> str:
    unknown = scopes - SCOPES
    if unknown:
        raise ValueError(f"unknown scopes: {sorted(unknown)}")
    now = int(time.time())
    claims = {
        "tid": str(tenant_id),
        "sub": subject,
        "scp": sorted(scopes),
        "iat": now,
        "exp": now + (ttl_s or settings.SERVICE_TOKEN_TTL_S),
        "aud": AUDIENCE,
    }
    return jwt.encode(claims, settings.SERVICE_TOKEN_SECRET.get_secret_value(), algorithm=ALGORITHM)


def verify_service_token(settings: Settings, token: str) -> ServiceIdentity:
    try:
        claims = jwt.decode(
            token,
            settings.SERVICE_TOKEN_SECRET.get_secret_value(),
            algorithms=[ALGORITHM],
            audience=AUDIENCE,
            options={"require": ["exp", "iat", "tid", "sub", "aud"]},
        )
        return ServiceIdentity(uuid.UUID(claims["tid"]), str(claims["sub"]), frozenset(claims.get("scp", [])))
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise HTTPException(401, "invalid service token") from exc


def service_token_resolver(settings: Settings) -> TenantResolver:
    """Tenant resolver: `Authorization: Bearer <service token>`. Stores the identity on request.state."""

    async def resolve(request: Request) -> uuid.UUID | None:
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            return None
        identity = verify_service_token(settings, auth.split(" ", 1)[1].strip())
        request.state.service_identity = identity
        return identity.tenant_id

    return resolve


def require_scope(scope: str) -> Callable[[Request], ServiceIdentity]:
    def dependency(request: Request) -> ServiceIdentity:
        identity: ServiceIdentity | None = getattr(request.state, "service_identity", None)
        if identity is None or scope not in identity.scopes:
            raise HTTPException(403, f"service token with scope {scope!r} required")
        return identity

    return dependency
