"""Clerk org -> tenant lookup policy (sign-in resolves the tenant before it is known).

A transaction that sets `app.lookup_clerk_org` can read the one tenants row with that clerk_org_id.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-11
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE POLICY org_lookup ON tenants FOR SELECT "
        "USING (clerk_org_id = NULLIF(current_setting('app.lookup_clerk_org', true), ''))"
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS org_lookup ON tenants")
