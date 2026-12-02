"""Add users.must_change_password.

The owner of a fresh install is created from OWNER_PASSWORD in .env. That is a
starting password somebody typed into a file, so the account is flagged and the
owner's first sign-in makes them choose their own. From then on the password
lives only in the database, hashed, and changes only in the app.
"""
from alembic import op
import sqlalchemy as sa


revision = "20261202_must_change_password"
down_revision = "20261202_drop_org_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("must_change_password", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("users", "must_change_password")
