"""Add files.language: the language a document is written in, detected at ingest.

Uploads used to carry language=English for every file whatever it held, and
nothing read the value. Now ingest reads the extracted text and records its
ISO 639-1 code (language/languages.detect_language). NULL means not yet detected,
or too little prose to tell.
"""
from alembic import op
import sqlalchemy as sa


revision = "20261205_file_language"
down_revision = "20261202_user_answer_language"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("files", sa.Column("language", sa.String(8), nullable=True))


def downgrade() -> None:
    op.drop_column("files", "language")
