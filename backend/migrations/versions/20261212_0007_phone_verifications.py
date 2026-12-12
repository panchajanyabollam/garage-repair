"""Phone verifications: a code read out by phone proves a staff number before it gets live transfers.

Expand-only: one new tenant table with RLS.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "phone_verifications",
        sa.Column("e164", sa.String(length=20), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("retell_call_id", sa.String(length=64), nullable=True),
        sa.Column("requested_by", sa.UUID(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_phone_verifications_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_phone_verifications")),
    )
    op.create_index(
        op.f("ix_phone_verifications_tenant_id"), "phone_verifications", ["tenant_id"], unique=False
    )
    op.create_index(op.f("ix_phone_verifications_e164"), "phone_verifications", ["e164"], unique=False)
    op.execute("ALTER TABLE phone_verifications ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE phone_verifications FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON phone_verifications FOR ALL "
        "USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id())"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON phone_verifications TO app_user, admin_user")


def downgrade() -> None:
    op.drop_index(op.f("ix_phone_verifications_e164"), table_name="phone_verifications")
    op.drop_index(op.f("ix_phone_verifications_tenant_id"), table_name="phone_verifications")
    op.drop_table("phone_verifications")
