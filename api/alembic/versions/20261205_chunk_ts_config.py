"""Index each chunk with its own document's word rules, not English for all.

chunks.tsv was GENERATED from to_tsvector('english', content): a French guide
was stemmed as English ("conserver" left whole, "registres" cut to
"registr"), so a French question parsed as French could not meet it. Now each
chunk carries ts_config, the Postgres text search config for its document's
detected language (language/languages.postgres_config), and tsv is generated from
that. Changing ts_config regenerates tsv. Default 'english', so a chunk whose
document has no detected language is indexed exactly as before.

Existing chunks are set from files.language below. The mapping is copied here,
frozen, as migrations should be; ingest uses the live one.
"""
from alembic import op


revision = "20261205_chunk_ts_config"
down_revision = "20261205_file_language"
branch_labels = None
depends_on = None

# language/languages.postgres_config as of 2026-12-05, for codes that do not map to
# 'english'. NULL and anything unlisted stay 'english' / become 'simple'.
_CONFIG = {
    "fr": "french", "es": "spanish", "pt": "portuguese", "de": "german",
    "it": "italian", "nl": "dutch", "ru": "russian",
    "ar": "arabic", "hy": "armenian", "eu": "basque", "ca": "catalan",
    "da": "danish", "fi": "finnish", "el": "greek", "hi": "hindi",
    "hu": "hungarian", "id": "indonesian", "ga": "irish", "lt": "lithuanian",
    "ne": "nepali", "no": "norwegian", "nb": "norwegian", "nn": "norwegian",
    "ro": "romanian", "sr": "serbian", "sv": "swedish", "ta": "tamil",
    "tr": "turkish", "yi": "yiddish",
}


def upgrade() -> None:
    op.execute("ALTER TABLE chunks ADD COLUMN ts_config regconfig NOT NULL DEFAULT 'english'")
    cases = " ".join(f"WHEN '{code}' THEN '{cfg}'" for code, cfg in _CONFIG.items())
    op.execute(
        f"""
        UPDATE chunks c
           SET ts_config = (CASE f.language {cases} ELSE 'simple' END)::regconfig
          FROM files f
         WHERE f.id = c.file_id AND f.language IS NOT NULL AND f.language <> 'en'
        """
    )
    op.execute("DROP INDEX IF EXISTS ix_chunks_tsv")
    op.execute("ALTER TABLE chunks DROP COLUMN tsv")
    op.execute(
        """
        ALTER TABLE chunks ADD COLUMN tsv tsvector
        GENERATED ALWAYS AS (to_tsvector(ts_config, coalesce(content, ''))) STORED
        """
    )
    op.execute("CREATE INDEX ix_chunks_tsv ON chunks USING gin (tsv)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_chunks_tsv")
    op.execute("ALTER TABLE chunks DROP COLUMN tsv")
    op.execute(
        """
        ALTER TABLE chunks ADD COLUMN tsv tsvector
        GENERATED ALWAYS AS (to_tsvector('english', coalesce(content, ''))) STORED
        """
    )
    op.execute("CREATE INDEX ix_chunks_tsv ON chunks USING gin (tsv)")
    op.execute("ALTER TABLE chunks DROP COLUMN ts_config")
