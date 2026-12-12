"""/v1/me (who am I) and the dev login (local/CI only)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from app.core.api.deps import Db
from app.core.auth import dev_session
from app.core.auth.principal import AnyUser
from app.core.db.session import tenant_session
from app.core.models import Tenant, User
from app.core.schemas.dashboard import DevLogin, DevSessionIn, DevSessionOut, MeOut, TenantBrief
from app.core.seed import DEMO_TENANTS, demo_tenant_id
from app.core.services import dashboard
from app.settings import Settings

router = APIRouter(prefix="/v1", tags=["me"])


@router.get("/me", response_model=MeOut)
async def me(db: Db, p: AnyUser) -> dict[str, Any]:
    if p.user_id is None:
        raise HTTPException(400, "sign in as a user (dev header requests have no user)")
    user = await db.get(User, p.user_id)
    tenant = await db.get(Tenant, p.tenant_id)
    if user is None or tenant is None:
        raise HTTPException(404, "user not found")
    tech = await dashboard.technician_for_user(db, user.id)
    return {
        "user_id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "locale": user.locale,
        "tenant": TenantBrief.model_validate(tenant),
        "technician_id": tech.id if tech else None,
    }


def _settings(request: Request) -> Settings:
    s: Settings = request.app.state.settings
    if not dev_session.enabled(s):
        raise HTTPException(404, "not found")
    return s


@router.get("/dev/logins", response_model=list[DevLogin])
async def dev_logins(request: Request) -> list[dict[str, Any]]:
    """Demo users to sign in as. Only when dev login is on (never staging/production)."""
    _settings(request)
    engine = getattr(request.app.state, "db_engine", None)
    out: list[dict[str, Any]] = []
    for spec in DEMO_TENANTS:
        tid = demo_tenant_id(spec["slug"])
        async with tenant_session(tid, engine) as db:
            tenant = await db.get(Tenant, tid)
            if tenant is None:
                continue
            for u in (await db.scalars(select(User).order_by(User.role, User.name))).all():
                out.append(
                    {
                        "tenant_id": tid,
                        "tenant_name": tenant.name,
                        "user_id": u.id,
                        "name": u.name,
                        "role": u.role,
                    }
                )
    return out


@router.post("/dev/session", response_model=DevSessionOut)
async def dev_login(request: Request, body: DevSessionIn) -> dict[str, str]:
    settings = _settings(request)
    engine = getattr(request.app.state, "db_engine", None)
    async with tenant_session(body.tenant_id, engine) as db:
        user = await db.get(User, body.user_id)
    if user is None:
        raise HTTPException(404, "no such user in that company")
    return {"token": dev_session.issue(settings, body.tenant_id, body.user_id)}
