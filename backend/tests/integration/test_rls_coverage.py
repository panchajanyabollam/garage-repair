"""RLS coverage (spec 5.6): every table with tenant_id has RLS enabled + forced and a policy with both
USING and WITH CHECK on the current tenant. New tables without RLS fail this test."""

from __future__ import annotations

import pytest
from sqlalchemy import text

import app.core.models  # noqa: F401
from app.core.db.base import Base
from app.core.db.rls import tenant_tables

pytestmark = pytest.mark.integration

TABLES_SQL = """
SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relispartition
  AND (EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attname = 'tenant_id'
               AND NOT a.attisdropped)
       OR c.relname = 'tenants')
"""

POLICIES_SQL = """
SELECT tablename, cmd, qual, with_check FROM pg_policies WHERE schemaname = 'public'
"""


async def test_every_tenant_table_has_forced_rls_and_both_policies(migrator_engine):
    async with migrator_engine.connect() as conn:
        tables = (await conn.execute(text(TABLES_SQL))).all()
        policies = (await conn.execute(text(POLICIES_SQL))).all()
    assert len(tables) >= 20
    by_table: dict[str, list] = {}
    for p in policies:
        by_table.setdefault(p.tablename, []).append(p)
    problems = []
    for name, rls, forced in tables:
        if not rls or not forced:
            problems.append(f"{name}: RLS enabled={rls} forced={forced}")
        ok = [
            p
            for p in by_table.get(name, [])
            if p.cmd == "ALL"
            and p.qual
            and p.with_check
            and "current_tenant_id()" in p.qual
            and "current_tenant_id()" in p.with_check
        ]
        if not ok:
            problems.append(f"{name}: missing ALL policy with USING and WITH CHECK on current_tenant_id()")
    assert not problems, "\n".join(problems)


async def test_models_and_database_agree_on_tenant_tables(migrator_engine):
    async with migrator_engine.connect() as conn:
        db_tables = {r.relname for r in (await conn.execute(text(TABLES_SQL))).all()} - {"tenants"}
    assert set(tenant_tables(Base.metadata)) == db_tables


async def test_app_role_has_no_bypass(migrator_engine):
    async with migrator_engine.connect() as conn:
        row = (
            await conn.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'app_user'"))
        ).one()
    assert row == (False, False)
