"""Create or update the three database roles on a managed Postgres (RDS) before migrations run.

Local/CI do this with infra/docker/postgres/01-roles.sql as the superuser. On RDS there is no superuser:
the master user (rds_superuser, CREATEROLE) runs this. Role names and passwords come from the three
connection URLs the app already has (DATABASE_URL, DATABASE_ADMIN_URL, DATABASE_MIGRATOR_URL), so
nothing is configured twice. Safe to run on every deploy.
"""

from __future__ import annotations

from urllib.parse import unquote, urlparse

import asyncpg

from app.settings import Settings


def _creds(url: str) -> tuple[str, str]:
    u = urlparse(url.replace("+asyncpg", ""))
    if not u.username or not u.password:
        raise SystemExit(f"database URL for {u.username or '?'} has no user/password")
    return unquote(u.username), unquote(u.password)


def _ident(name: str) -> str:
    if not name.replace("_", "").isalnum():
        raise SystemExit(f"unexpected role name {name!r}")
    return f'"{name}"'


async def bootstrap(settings: Settings) -> list[str]:
    if not settings.DATABASE_MASTER_URL:
        raise SystemExit("DATABASE_MASTER_URL is not set")
    master_url = settings.DATABASE_MASTER_URL.get_secret_value().replace("+asyncpg", "")
    db_name = urlparse(master_url).path.lstrip("/") or "doordesk"
    roles = {
        "migrator": (_creds(settings.DATABASE_MIGRATOR_URL), "NOBYPASSRLS"),
        "app": (_creds(settings.DATABASE_URL), "NOBYPASSRLS"),
        "admin": (_creds(settings.DATABASE_ADMIN_URL), "BYPASSRLS"),
    }
    done: list[str] = []
    conn = await asyncpg.connect(master_url)
    try:
        master = await conn.fetchval("SELECT current_user")
        for (user, password), rls in roles.values():
            exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", user)
            verb = "ALTER" if exists else "CREATE"
            pw = password.replace("'", "''")
            try:
                # No NOSUPERUSER: new roles never are, and on RDS only a superuser may mention it in ALTER.
                await conn.execute(f"{verb} ROLE {_ident(user)} LOGIN PASSWORD '{pw}' {rls}")
            except asyncpg.InsufficientPrivilegeError as exc:
                raise SystemExit(f"could not {verb.lower()} role {user} with {rls}: {exc}") from exc
            done.append(f"{'altered' if exists else 'created'} {user}")
        migrator = _ident(roles["migrator"][0][0])
        await conn.execute(f"GRANT {migrator} TO {_ident(master)}")  # needed to hand over ownership
        await conn.execute(f'ALTER DATABASE "{db_name}" OWNER TO {migrator}')
        await conn.execute(f"ALTER SCHEMA public OWNER TO {migrator}")
        app_user, admin_user = _ident(roles["app"][0][0]), _ident(roles["admin"][0][0])
        await conn.execute(f"GRANT USAGE ON SCHEMA public TO {app_user}, {admin_user}")
    finally:
        await conn.close()
    return done
