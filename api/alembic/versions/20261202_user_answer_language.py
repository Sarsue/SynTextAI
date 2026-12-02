"""Add users.answer_language: each person's answer language.

Settings had a Language menu until the frontend rebuild dropped it, after which
every question was sent as "english" and every answer came back in English.
NULL, the default, means answers follow the language of the question.
"""
from alembic import op
import sqlalchemy as sa


revision = "20261202_user_answer_language"
down_revision = "20261202_must_change_password"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("answer_language", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "answer_language")
