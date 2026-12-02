"""Add instance_settings: first-run setup state and the home company.

One row. A fresh install starts with setup not done; the first start creates the
company and its owner from OWNER_EMAIL, OWNER_PASSWORD and COMPANY_NAME in .env.
An install that already has organizations is treated as set up, with its oldest
organization as home.

Joining is by invitation only from here on, which replaces the OPEN_REGISTRATION
environment variable.
"""
from alembic import op
import sqlalchemy as sa


revision = "20261201_instance_settings"
down_revision = "20261129_org_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "instance_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "home_organization_id",
            sa.Integer(),
            sa.ForeignKey("organizations.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("setup_completed_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("id = 1", name="ck_instance_settings_single_row"),
    )
    # The single row, seeded from what is already there.
    op.execute(
        """
        INSERT INTO instance_settings (id, home_organization_id, setup_completed_at)
        SELECT 1,
               (SELECT MIN(id) FROM organizations),
               CASE WHEN EXISTS (SELECT 1 FROM organizations) THEN now() ELSE NULL END
        """
    )


def downgrade() -> None:
    op.drop_table("instance_settings")
