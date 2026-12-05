"""Split Chinese into two-character pairs for keyword search.

Chinese writes no spaces between words, so Postgres kept a whole Chinese
sentence as one token and exact-word search could never match inside it:
on the multilingual benchmark, 1 of 9 questions with Chinese on either side
had its page in the keyword arm's top 10.

public.cjk_pairs(text) rewrites every run of Han characters as its
overlapping two-character pairs (社会安全税 -> 社会 会安 安全 全税; a lone
character stays itself), after joining Han characters that a line break or
space split apart (PDF text breaks words across lines: 金 / 额). Text with no
Han characters comes back unchanged, so every other document indexes exactly
as before. chunks.tsv is regenerated through it, and search passes the
question through the same function, so both sides split alike.

Measured 2026-12-05, keyword arm alone, same 9 questions, answer page in the
top 10: whole sentence 1, jieba dictionary splitting 5, pairs 7, pairs plus
single characters 7. Pairs need no dictionary and no Python at index time.
"""
from alembic import op


revision = "20261205_cjk_pairs"
down_revision = "20261205_chunk_ts_config"
branch_labels = None
depends_on = None

_HAN = r"㐀-鿿豈-﫿"  # CJK Extension A, Unified, Compatibility

FUNCTION = r"""
CREATE OR REPLACE FUNCTION public.cjk_pairs(t text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $f$
  SELECT CASE WHEN t !~ '[{H}]' THEN t ELSE (
    SELECT string_agg(
             CASE WHEN m[1] IS NULL THEN m[2] ELSE
               (SELECT string_agg(substr(m[1], i, 2), ' ' ORDER BY i)
                  FROM generate_series(1, greatest(char_length(m[1]) - 1, 1)) AS i)
             END, ' ' ORDER BY n)
      FROM regexp_matches(
             regexp_replace(t, '([{H}])\s+(?=[{H}])', '\1', 'g'),
             '([{H}]+)|([^{H}]+)', 'g') WITH ORDINALITY AS r(m, n)) END
$f$
""".replace("{H}", _HAN)


def _regenerate_tsv(expr: str) -> None:
    op.execute("DROP INDEX IF EXISTS ix_chunks_tsv")
    op.execute("ALTER TABLE chunks DROP COLUMN tsv")
    op.execute(f"ALTER TABLE chunks ADD COLUMN tsv tsvector GENERATED ALWAYS AS ({expr}) STORED")
    op.execute("CREATE INDEX ix_chunks_tsv ON chunks USING gin (tsv)")


def upgrade() -> None:
    op.execute(FUNCTION)
    _regenerate_tsv("to_tsvector(ts_config, public.cjk_pairs(coalesce(content, '')))")


def downgrade() -> None:
    _regenerate_tsv("to_tsvector(ts_config, coalesce(content, ''))")
    op.execute("DROP FUNCTION IF EXISTS public.cjk_pairs(text)")
