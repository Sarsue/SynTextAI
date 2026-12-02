"""Drop organizations.status: there is no hosted service to pause a company in.

Syntext is self-hosted only (decided 2026-12-02). The status column was the
access switch for a hosted service that would pause a customer who stopped
paying. A self-hosted owner never pauses their own company; they remove a person
in Team, and somebody who belongs to no company is refused on their next request.
"""
from alembic import op
import sqlalchemy as sa


revision = "20261202_drop_org_status"
down_revision = "20261201_instance_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("organizations", "status")


def downgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column("status", sa.String(), nullable=False, server_default="active"),
    )
