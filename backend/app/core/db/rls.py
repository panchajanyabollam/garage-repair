"""Row-Level Security helpers (spec 5.6).

The policies themselves are created by migrations (see migrations/versions/*_0001_*). Each tenant table gets
RLS enabled + forced and one `tenant_isolation` policy for all commands, with both USING and WITH CHECK on
`tenant_id = current_tenant_id()`; `tenants` is keyed on `id`. `current_tenant_id()` reads the
transaction-local `app.tenant_id` and is NULL when unset, so every policy then matches zero rows.
"""

from __future__ import annotations

from sqlalchemy import MetaData


def tenant_tables(metadata: MetaData) -> list[str]:
    """Model tables that carry tenant_id, so must have RLS (checked by test_rls_coverage)."""
    return sorted(name for name, t in metadata.tables.items() if "tenant_id" in t.c)
