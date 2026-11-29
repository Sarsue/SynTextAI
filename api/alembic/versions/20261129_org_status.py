"""Add organizations.status for the access switch.

A tenant is "active" (the default, so every existing org and every self-hosted
install keeps working untouched) or "suspended". Suspended blocks sign-in for
everyone in the org on their next request while leaving all their data in place.
This is the lever the hosted service uses when a customer stops paying; it is
access control, not billing.

The column is added NOT NULL with a server default of "active", so the backfill
is implicit and no existing row needs touching.
"""
from alembic import op
import sqlalchemy as sa


revision = "20261129_org_status"
down_revision = "20261128_local_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column(
            "status",
            sa.String(),
            nullable=False,
            server_default="active",
        ),
    )


def downgrade() -> None:
    op.drop_column("organizations", "status")
