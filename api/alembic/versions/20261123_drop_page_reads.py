"""Drop page_reads: the cache of hosted vision reads.

It existed so an interrupted ingest did not pay the vision model twice for the
same page (20260812_page_reads). Docling reads every page locally at no
per-page cost since 2026-11-23, so nothing writes or reads it.

Downgrade recreates the empty table; the cached reads are not recoverable and
were never a record, only money saved.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261123_drop_page_reads"
down_revision = "20260829_oauth_server"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("idx_page_reads_file_page", table_name="page_reads")
    op.drop_table("page_reads")


def downgrade() -> None:
    op.create_table(
        "page_reads",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("file_id", sa.Integer(), sa.ForeignKey("files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("flags", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("idx_page_reads_file_page", "page_reads", ["file_id", "page_number"], unique=True)
