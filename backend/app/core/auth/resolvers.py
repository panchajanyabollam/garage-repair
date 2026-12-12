"""Tenant + principal resolution for every request (BUILD_SPEC 5.6, 17).

Bearer tokens are told apart by header and audience before verification:
- HS256, aud `doordesk-core`: service token (agent, workers)
- HS256, aud `doordesk-dev-session`: dev login (local/test only)
- RS256: Clerk session token (also read from the `__session` cookie for same-origin requests)
EventSource can't send headers, so `?access_token=` is accepted on the SSE stream path only.
"""

from __future__ import annotations

import uuid
from typing import Any

import jwt
from fastapi import HTTPException, Request

from app.core.auth import dev_session
from app.core.auth.clerk import ClerkError, ClerkVerifier
from app.core.auth.principal import Principal
from app.core.auth.service_tokens import AUDIENCE as SERVICE_AUDIENCE
from app.core.auth.service_tokens import verify_service_token
from app.core.auth.tenant_context import DEV_TENANT_HEADER, TenantResolver
from app.core.db.session import tenant_session
from app.core.services import auth as auth_svc
from app.settings import Settings

QUERY_TOKEN_PATHS = ("/v1/events/stream",)
# A signed-in Clerk user whose organization has no company yet may call only these (self-serve signup).
SIGNUP_PATHS = ("/v1/signup",)
ROLES = ("owner", "office", "technician")


def _token(request: Request) -> tuple[str | None, bool]:
    """(token, from_cookie)."""
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth.split(" ", 1)[1].strip(), False
    if request.url.path in QUERY_TOKEN_PATHS and request.query_params.get("access_token"):
        return request.query_params["access_token"], False
    cookie = request.cookies.get("__session")
    if cookie:
        return cookie, True
    return None, False


async def _user_principal(
    request: Request, tenant_id: uuid.UUID, user: Any, subject: str | None
) -> Principal:
    if user is None or user.role not in ROLES:
        raise HTTPException(403, "you don't have access to this company yet")
    return Principal("user", tenant_id, role=user.role, user_id=user.id, subject=subject)


def bearer_resolver(settings: Settings, clerk: ClerkVerifier | None) -> TenantResolver:
    async def resolve(request: Request) -> uuid.UUID | None:
        token, from_cookie = _token(request)
        if not token:
            return None
        try:
            header = jwt.get_unverified_header(token)
            unverified = jwt.decode(token, options={"verify_signature": False})
        except jwt.PyJWTError as exc:
            if from_cookie:
                return None
            raise HTTPException(401, "malformed token") from exc
        engine = getattr(request.app.state, "db_engine", None)
        alg, aud = header.get("alg"), unverified.get("aud")
        if alg == "HS256" and aud == SERVICE_AUDIENCE and not from_cookie:
            identity = verify_service_token(settings, token)
            request.state.service_identity = identity
            request.state.principal = Principal("service", identity.tenant_id, subject=identity.subject)
            return identity.tenant_id
        if alg == "HS256" and aud == dev_session.AUDIENCE:
            tid, uid = dev_session.verify(settings, token)
            async with tenant_session(tid, engine) as db:
                user = await auth_svc.user_by_id(db, uid)
            request.state.principal = await _user_principal(request, tid, user, None)
            return tid
        if alg == "RS256":
            if clerk is None:
                raise HTTPException(401, "sign-in is not configured")
            try:
                session = clerk.verify(token)
            except ClerkError as exc:
                raise HTTPException(401, str(exc)) from exc
            if request.url.path in SIGNUP_PATHS:
                request.state.clerk_session = session  # the signup route checks org + user itself
                return None
            if not session.org_id:
                raise HTTPException(403, "choose a company first")
            org_tid = await auth_svc.tenant_for_clerk_org(session.org_id, engine)
            if org_tid is None:
                raise HTTPException(403, "this organization has no company set up")
            async with tenant_session(org_tid, engine) as db:
                user = await auth_svc.user_by_clerk_id(db, session.user_id)
            request.state.principal = await _user_principal(request, org_tid, user, session.user_id)
            return org_tid
        raise HTTPException(401, "unsupported token")

    return resolve


def dev_principal_resolver(settings: Settings) -> TenantResolver:
    """`X-Tenant-ID` (+ optional `X-Dev-Role`) for local tools and tests. Never in staging/production."""

    async def resolve(request: Request) -> uuid.UUID | None:
        if settings.is_deployed:
            return None
        raw = request.headers.get(DEV_TENANT_HEADER)
        if not raw:
            return None
        try:
            tid = uuid.UUID(raw)
        except ValueError as exc:
            raise HTTPException(400, "invalid tenant id") from exc
        role = request.headers.get("x-dev-role", "owner")
        if role not in ROLES:
            raise HTTPException(400, "invalid dev role")
        request.state.principal = Principal("dev", tid, role=role)  # type: ignore[arg-type]
        return tid

    return resolve


def default_resolvers(settings: Settings, clerk: ClerkVerifier | None = None) -> list[TenantResolver]:
    return [bearer_resolver(settings, clerk), dev_principal_resolver(settings)]
