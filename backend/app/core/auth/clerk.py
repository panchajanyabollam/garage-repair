"""Clerk session tokens (BUILD_SPEC D9, 17), verified per Clerk's manual JWT verification guide:

RS256 signature against the instance JWKS (or a PEM key, networkless), `exp`/`nbf`, `iss` = the Frontend
API URL, `azp` (when present) in the allowed origins, and `sts != pending`. The active organization is the
`o` claim (`o.id`); org -> tenant via `tenants.clerk_org_id`, user -> `users.clerk_user_id`. Our `users.role`
is the source of truth for permissions (Clerk role `o.rol` is informational).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import jwt

from app.settings import Settings

LEEWAY_S = 5


class ClerkError(Exception):
    pass


@dataclass(frozen=True)
class ClerkSession:
    user_id: str
    org_id: str | None
    org_role: str | None
    session_id: str | None


class ClerkVerifier:
    def __init__(
        self,
        *,
        issuer: str | None,
        jwks_url: str | None = None,
        public_key: Any = None,
        authorized_parties: list[str] | None = None,
    ) -> None:
        self._issuer = issuer
        self._key = public_key
        self._jwks = jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=3600) if jwks_url else None
        self._parties = set(authorized_parties or [])

    @classmethod
    def from_settings(cls, s: Settings) -> ClerkVerifier | None:
        if not (s.CLERK_JWT_KEY or s.CLERK_JWKS_URL):
            return None
        return cls(
            issuer=s.CLERK_ISSUER,
            jwks_url=None if s.CLERK_JWT_KEY else s.CLERK_JWKS_URL,
            public_key=s.CLERK_JWT_KEY,
            authorized_parties=s.CLERK_AUTHORIZED_PARTIES,
        )

    def _signing_key(self, token: str) -> Any:
        if self._key is not None:
            return self._key
        assert self._jwks is not None
        return self._jwks.get_signing_key_from_jwt(token).key

    def verify(self, token: str) -> ClerkSession:
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                self._signing_key(token),
                algorithms=["RS256"],
                issuer=self._issuer,
                leeway=LEEWAY_S,
                options={"require": ["exp", "sub"], "verify_aud": False, "verify_iss": bool(self._issuer)},
            )
        except (jwt.PyJWTError, ValueError) as exc:
            raise ClerkError(f"invalid session token: {exc}") from exc
        azp = claims.get("azp")
        if azp and self._parties and azp not in self._parties:
            raise ClerkError("token from an origin we don't serve")
        if claims.get("sts") == "pending":
            raise ClerkError("session pending: user has no organization yet")
        org = claims.get("o") or {}
        return ClerkSession(
            user_id=str(claims["sub"]),
            org_id=org.get("id"),
            org_role=org.get("rol"),
            session_id=claims.get("sid"),
        )
