"""Onboarding + billing (phase 7): provisioning_steps (RLS), tenant billing/onboarding columns, and a
Stripe customer -> tenant lookup policy (webhooks arrive before the tenant is known).

Expand-only: new table, nullable/defaulted columns, one new policy.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tenants", sa.Column("billing_status", sa.String(length=16), server_default="none", nullable=False)
    )
    op.add_column("tenants", sa.Column("trial_ends_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tenants", sa.Column("grace_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "tenants",
        sa.Column(
            "onboarding",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.create_table(
        "provisioning_steps",
        sa.Column("step", sa.String(length=32), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_provisioning_steps_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_provisioning_steps")),
        sa.UniqueConstraint("tenant_id", "step", name=op.f("uq_provisioning_steps_tenant_id_step")),
    )
    op.create_index(
        op.f("ix_provisioning_steps_tenant_id"), "provisioning_steps", ["tenant_id"], unique=False
    )
    op.execute("ALTER TABLE provisioning_steps ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE provisioning_steps FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON provisioning_steps FOR ALL "
        "USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id())"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON provisioning_steps TO app_user, admin_user")
    op.execute(
        "CREATE POLICY stripe_lookup ON tenants FOR SELECT "
        "USING (stripe_customer_id = NULLIF(current_setting('app.lookup_stripe_customer', true), ''))"
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS stripe_lookup ON tenants")
    op.drop_index(op.f("ix_provisioning_steps_tenant_id"), table_name="provisioning_steps")
    op.drop_table("provisioning_steps")
    op.drop_column("tenants", "onboarding")
    op.drop_column("tenants", "grace_until")
    op.drop_column("tenants", "trial_ends_at")
    op.drop_column("tenants", "billing_status")
