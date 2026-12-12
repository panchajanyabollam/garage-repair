"""Dev login: a signed session token for a demo tenant's user, no Clerk needed (local, CI, Playwright).

Never accepted in staging or production, whatever AUTH_DEV_LOGIN says.
"""

from __future__ import annotations

import time
import uuid

import jwt
from fastapi import HTTPException

from app.settings import Settings

AUDIENCE = "doordesk-dev-session"
ALGORITHM = "HS256"


def enabled(settings: Settings) -> bool:
    return settings.AUTH_DEV_LOGIN and not settings.is_deployed


def issue(settings: Settings, tenant_id: uuid.UUID, user_id: uuid.UUID, ttl_s: int = 12 * 3600) -> str:
    if not enabled(settings):
        raise HTTPException(404, "dev login is off")
    now = int(time.time())
    claims = {"tid": str(tenant_id), "uid": str(user_id), "iat": now, "exp": now + ttl_s, "aud": AUDIENCE}
    return jwt.encode(claims, settings.SERVICE_TOKEN_SECRET.get_secret_value(), algorithm=ALGORITHM)


def verify(settings: Settings, token: str) -> tuple[uuid.UUID, uuid.UUID]:
    if not enabled(settings):
        raise HTTPException(401, "dev sessions are not accepted here")
    try:
        c = jwt.decode(
            token,
            settings.SERVICE_TOKEN_SECRET.get_secret_value(),
            algorithms=[ALGORITHM],
            audience=AUDIENCE,
            options={"require": ["exp", "tid", "uid", "aud"]},
        )
        return uuid.UUID(c["tid"]), uuid.UUID(c["uid"])
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise HTTPException(401, "invalid dev session") from exc
