"""Exact-word search for Japanese.

Japanese writes no spaces, so Postgres kept a run of kanji and kana as one
token and a question matched almost nothing: on 40,000 Japanese Wikipedia
passages with 150 questions by native speakers (MIRACL, 2026-12-14), the
keyword arm alone had an answer in its top 10 for 20 of them.

Japanese changes script where words change. Hiragana carries the grammar, kanji
and katakana the words. So for Japanese text public.cjk_pairs now drops the
hiragana, keeps katakana words and short kanji words whole, and splits longer
kanji runs into overlapping threes (標準控除はいくら -> 標準控 準控除).

Chinese stays in pairs. The two cannot share a rule:

    answer in top 10, of 150     before   threes   pairs   this
    Japanese                       20       98       69     99
    Chinese                        59       51       59     59

A question does not say which language its pages are in, and a short Japanese
one can be all kanji, so public.cjk_query gives the question both ways. A page
is only ever split one way, so the other half matches nothing on it.

Korean was measured too and is left alone: it has spaces, and splitting it into
pairs took 67 of 150 down to 51 (threes: 65).

Only passages with hiragana are written again, so an install with no Japanese
documents migrates at once.
"""
from alembic import op


revision = "20261214_japanese_words"
down_revision = "20261212_addon_settings"
branch_labels = None
depends_on = None

_HAN = r"\u3400-\u9fff\uf900-\ufaff".encode().decode("unicode_escape")  # CJK Extension A, Unified, Compatibility
_HIRAGANA = r"\u3041-\u3096".encode().decode("unicode_escape")


def _sql(body: str) -> str:
    return body.replace("{H}", _HAN).replace("{K}", _HIRAGANA)


# Runs of Han characters as overlapping pieces of `size`; a shorter run stays
# whole. Characters a line break split apart are joined first.
SPLIT = r"""
CREATE OR REPLACE FUNCTION public.cjk_split(t text, size int) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $f$
  SELECT string_agg(
           CASE WHEN m[1] IS NULL THEN m[2] ELSE
             (SELECT string_agg(substr(m[1], i, size), ' ' ORDER BY i)
                FROM generate_series(1, greatest(char_length(m[1]) - size + 1, 1)) AS i)
           END, ' ' ORDER BY n)
    FROM regexp_matches(
           regexp_replace(t, '([{H}])\s+(?=[{H}])', '\1', 'g'),
           '([{H}]+)|([^{H}]+)', 'g') WITH ORDINALITY AS r(m, n)
$f$
"""

# The page. Two hiragana in a row mean Japanese; one alone does not (Chinese
# shop names borrow a single character).
PAGE = r"""
CREATE OR REPLACE FUNCTION public.cjk_pairs(t text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $f$
  SELECT CASE WHEN t ~ '[{K}]{2}' THEN coalesce(public.cjk_split(regexp_replace(t, '[{K}]+', ' ', 'g'), 3), '')
              WHEN t ~ '[{H}]' THEN public.cjk_split(t, 2)
              ELSE t END
$f$
"""

QUESTION = r"""
CREATE OR REPLACE FUNCTION public.cjk_query(t text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $f$
  SELECT CASE WHEN t !~ '[{H}{K}]' THEN t ELSE
    coalesce(public.cjk_split(regexp_replace(t, '[{K}]+', ' ', 'g'), 2) || ' ' ||
             public.cjk_split(regexp_replace(t, '[{K}]+', ' ', 'g'), 3), '') END
$f$
"""

# As 20261205_cjk_pairs left it.
BEFORE = r"""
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
"""


def _write_japanese_again() -> None:
    # tsv is generated from content, so writing content writes it again.
    op.execute(_sql("UPDATE chunks SET content = content WHERE content ~ '[{K}]{2}'"))


def upgrade() -> None:
    for body in (SPLIT, PAGE, QUESTION):
        op.execute(_sql(body))
    _write_japanese_again()


def downgrade() -> None:
    op.execute(_sql(BEFORE))
    _write_japanese_again()
    op.execute("DROP FUNCTION IF EXISTS public.cjk_query(text)")
    op.execute("DROP FUNCTION IF EXISTS public.cjk_split(text, int)")
