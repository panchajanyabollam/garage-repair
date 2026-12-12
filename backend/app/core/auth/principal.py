"""Who is calling (BUILD_SPEC 17): a dashboard user, the agent/workers, or a local dev request.

Resolvers put a `Principal` on `request.state.principal`; routers declare who may call them with
`require_roles(...)`. Roles are enforced here, server-side, never only in the UI.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Request

Role = Literal["owner", "office", "technician"]
Kind = Literal["user", "service", "dev"]

STAFF: tuple[Role, ...] = ("owner", "office")
EVERYONE: tuple[Role, ...] = ("owner", "office", "technician")


@dataclass(frozen=True)
class Principal:
    kind: Kind
    tenant_id: uuid.UUID
    role: Role | None = None  # users; dev requests act as the role they asked for (default owner)
    user_id: uuid.UUID | None = None
    subject: str | None = None  # service token subject / Clerk user id


def principal(request: Request) -> Principal:
    p: Principal | None = getattr(request.state, "principal", None)
    if p is None:
        raise HTTPException(401, "not signed in")
    return p


def require_roles(*roles: Role, allow_service: bool = True) -> Callable[[Request], Principal]:
    """Dependency: users must hold one of `roles`. Service tokens (agent/workers) pass unless
    `allow_service=False`."""

    def dependency(request: Request) -> Principal:
        p = principal(request)
        if p.kind == "service":
            if allow_service:
                return p
            raise HTTPException(403, "not available to service tokens")
        if p.role not in roles:
            raise HTTPException(403, "your role can't do this")
        return p

    return dependency


CurrentPrincipal = Annotated[Principal, Depends(principal)]
Staff = Depends(require_roles(*STAFF))
Owner = Depends(require_roles("owner"))
AnyUser = Annotated[Principal, Depends(require_roles(*EVERYONE, allow_service=False))]
AnyUserDep = Depends(require_roles(*EVERYONE, allow_service=False))
