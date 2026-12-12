"""A phone number may move between companies: unique only among live (not released) rows.

Expand then contract in one step: the partial unique index is created before the old constraint is
dropped, so uniqueness of live numbers holds throughout.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "uq_phone_numbers_e164_live",
        "phone_numbers",
        ["e164"],
        unique=True,
        postgresql_where=sa.text("status <> 'released'"),
    )
    op.drop_constraint("uq_phone_numbers_e164", "phone_numbers", type_="unique")


def downgrade() -> None:
    op.create_unique_constraint("uq_phone_numbers_e164", "phone_numbers", ["e164"])
    op.drop_index("uq_phone_numbers_e164_live", table_name="phone_numbers")
