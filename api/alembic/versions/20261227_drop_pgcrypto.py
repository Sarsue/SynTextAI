"""Remove pgcrypto, which nothing has used.

Installs made before 2026-12-24 were given it by an early migration. The version
without Docker does not have it, so a backup that asks for it could not be put
back there. Where the database belongs to somebody else (a managed one), it stays.
"""
from alembic import op


revision = "20261227_drop_pgcrypto"
down_revision = "20261214_japanese_words"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            DROP EXTENSION IF EXISTS pgcrypto;
        EXCEPTION WHEN insufficient_privilege OR dependent_objects_still_exist THEN
            RAISE NOTICE 'pgcrypto stays: %', SQLERRM;
        END $$
    """)


def downgrade() -> None:
    pass
