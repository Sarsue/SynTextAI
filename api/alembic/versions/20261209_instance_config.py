"""Install settings kept in the database, so a first start needs no .env.

The internal secret is generated on first start; the setup code guards the
first-run setup page; the model key is entered on that page.

Revision ID: 20261209_instance_config
Revises: 20261205_cjk_pairs
"""
import sqlalchemy as sa
from alembic import op

revision = "20261209_instance_config"
down_revision = "20261205_cjk_pairs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("instance_settings", sa.Column("internal_secret", sa.String(), nullable=True))
    op.add_column("instance_settings", sa.Column("setup_code", sa.String(), nullable=True))
    op.add_column("instance_settings", sa.Column("model_access_key", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("instance_settings", "model_access_key")
    op.drop_column("instance_settings", "setup_code")
    op.drop_column("instance_settings", "internal_secret")
