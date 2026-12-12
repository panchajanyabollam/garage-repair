"""Inbound number lookup policy on phone_numbers; retell_agents.retell_llm_id (phase 4)

A Retell webhook names the dialled number before we know the tenant. This permissive SELECT policy lets a
transaction that sets `app.lookup_e164` read the one phone_numbers row for that number, and nothing else.
It is OR-ed with `tenant_isolation`; writes are still tenant-only.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-11 22:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("retell_agents", sa.Column("retell_llm_id", sa.String(length=64), nullable=True))
    op.execute(
        "CREATE POLICY number_lookup ON phone_numbers FOR SELECT "
        "USING (e164 = NULLIF(current_setting('app.lookup_e164', true), ''))"
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS number_lookup ON phone_numbers")
    op.drop_column("retell_agents", "retell_llm_id")
