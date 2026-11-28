"""Local accounts: password hash on users, plus session and reset tables.

SyntextAI is self-hosted and no longer uses Firebase for sign-in. Accounts now
hold their own password, sign-in issues a session, and a forgotten password is
reset through a one-time link. This adds the three pieces of storage that needs:

  - users.password_hash: the argon2 hash of the account password, nullable
    because an invited-but-not-yet-set account and a future SSO account have no
    password.
  - user_sessions: one row per signed-in browser, holding the hash of the
    session token (never the token itself).
  - password_reset_tokens: one-time, expiring reset links, also stored as a hash.

The downgrade drops all three, which is lossless in the sense that matters: the
rows are credentials, not customer content.
"""
from alembic import op
import sqlalchemy as sa


revision = "20261128_local_accounts"
down_revision = "20261127_drop_billing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("password_hash", sa.String(), nullable=True))

    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "ix_user_sessions_token_hash", "user_sessions", ["token_hash"], unique=True
    )
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"])

    op.create_table(
        "password_reset_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "ix_password_reset_tokens_token_hash",
        "password_reset_tokens",
        ["token_hash"],
        unique=True,
    )
    op.create_index(
        "ix_password_reset_tokens_user_id", "password_reset_tokens", ["user_id"]
    )


def downgrade() -> None:
    op.drop_table("password_reset_tokens")
    op.drop_table("user_sessions")
    op.drop_column("users", "password_hash")
