"""Add-on settings, kept by the add-on toolbox (api/addon/settings.py).

One row per add-on, setting and scope: the whole install (workspace_id NULL)
or one workspace. Deleting a workspace deletes its add-on settings with it.

Revision ID: 20261212_addon_settings
Revises: 20261209_instance_config
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261212_addon_settings"
down_revision = "20261209_instance_config"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "addon_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("addon", sa.String(40), nullable=False),
        sa.Column("workspace_id", sa.Integer(),
                  sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=True),
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column("value", postgresql.JSONB(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    # NULL workspace means the install; Postgres treats NULLs as distinct in a
    # plain unique index, so the two scopes each get their own.
    op.create_index("uq_addon_settings_install", "addon_settings", ["addon", "key"],
                    unique=True, postgresql_where=sa.text("workspace_id IS NULL"))
    op.create_index("uq_addon_settings_workspace", "addon_settings", ["addon", "workspace_id", "key"],
                    unique=True, postgresql_where=sa.text("workspace_id IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("uq_addon_settings_workspace", table_name="addon_settings")
    op.drop_index("uq_addon_settings_install", table_name="addon_settings")
    op.drop_table("addon_settings")
