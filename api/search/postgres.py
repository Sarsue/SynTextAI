"""Search on Postgres: pgvector for meaning, full-text for words and identifiers.

The engine behind the web Docker image. Moved here unchanged from
AsyncFileRepository.hybrid_search on 2026-12-02 so search sits behind the
SearchIndex interface (api/search/base.py); api/evals/search_parity.py showed
every one of 153 recorded searches returning identical results after the move.
"""
import logging
import os
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from ..repositories.async_base_repository import AsyncBaseRepository
from .base import SearchIndex, SearchUnavailable

logger = logging.getLogger(__name__)


# Tokens that identify an answer rather than describe it: numbers, error codes,
# model designations, fractions. On the HVAC manuals (1,528 chunks) "251" is in
# 3 chunks and "temperature" in 215, and every question that failed on
# 2026-08-14 had that shape: the one token that names the page drowned by
# ordinary words. They count LITERAL_BOOST times as much as another word, when
# they are in fact rare in the documents being searched.
_LITERAL_TOKEN = re.compile(r"\b(?:\d+(?:[./]\d+)?|[A-Za-z]{1,2}\d{1,4})\b")

# Letter-digit pairs that are grid references or list markers rather than part
# names. Kept deliberately short: the pattern above requires a digit, so ordinary
# words like "in" and "at" can never reach here and listing them was noise.
_LITERAL_STOPWORDS = {"a1", "a2", "b1", "b2"}


def literal_tokens(query: str) -> List[str]:
    """The identifying tokens in a question, most specific first."""
    seen: List[str] = []
    for raw in _LITERAL_TOKEN.findall(query or ""):
        tok = raw.lower()
        if tok in _LITERAL_STOPWORDS or tok in seen:
            continue
        # A bare 0-10 is a quantity ("10 degrees"), not an identifier, and
        # matches a large share of a technical corpus.
        if tok.isdigit() and len(tok) <= 2 and int(tok) <= 10:
            continue
        seen.append(tok)
    return seen[:8]


class PostgresSearchIndex(AsyncBaseRepository, SearchIndex):
    """Hybrid search in Postgres: closeness in meaning, plus the share of the
    question's telling words a passage has.

    HOW A PASSAGE IS SCORED

        cosine(question, passage) + WORD_WEIGHT * share

    Each word of the question weighs by how rare it is among the passages being
    searched (inverse document frequency), so "the report" weighs little and
    "recapture" a lot. `share` is the weight of the words this passage has over
    the weight of all of them: 1 when it has every one, near 0 when it only has
    the ordinary ones. How often a word repeats is not counted; it made no
    difference on passages this short.

    WHY NOT RANKED LISTS ANY MORE (2026-12-14)

    Until then three lists (meaning, words, identifying tokens) were merged by
    position. Position hides how good a match is: the best of a hundred poor
    word matches got the same vote as a perfect one. A French question about an
    English report matches only stray words, and those outvoted the meaning. The
    word list also had no notion of rarity, and the token list never checked its
    tokens were rare: "2024" in a question about 2024 reports got as many votes
    as the meaning of the whole question.

    Found on ViDoRe V3 (api/evals/vidore.py), where our search scored below its
    own meaning half alone. NDCG@10 on its 1,908 questions, then our own sets'
    pages in the first 5 results:

                              ViDoRe HR   HVAC   small business   11 languages
        three lists             32.8     19/20       18/27           43/51
        meaning alone           41.1     13/20       18/27           46/51
        this                    43.9     20/20       17/27           44/51

    The weight is not a lucky pick: 0.2 to 0.6 all scored 43.5 to 44.5 and 19 or
    20 of 20. Rarity is counted per language, because among documents in ten
    languages every English word looks rare.
    """

    WORD_WEIGHT = float(os.getenv("SEARCH_WORD_WEIGHT", "0.3"))
    LITERAL_BOOST = 5.0
    # A token in more than this share of the passages identifies nothing.
    LITERAL_MAX_SHARE = 0.02
    DEFAULT_TOP_K = 10
    # Passages taken from each half before scoring: well over top_k, so one
    # that only one half ranks well is still scored on both.
    CANDIDATE_POOL = 100
    # Up to this many passages are compared one by one; more go through the
    # vector index. The index picks the nearest passages of the WHOLE install
    # and only then drops the ones out of scope: a 60-passage workspace beside
    # 72,000 others got none of its own back, and search quietly went by words
    # alone (2026-12-14). Comparing 10,000 takes about 0.2 s.
    EXACT_UP_TO = 10_000

    async def search(
        self,
        user_id: int,
        query: str,
        query_embedding: Optional[List[float]],
        workspace_id: Optional[int] = None,
        file_id: Optional[int] = None,
        top_k: Optional[int] = None,
        accessible_workspace_ids: Optional[List[int]] = None,
    ) -> List[Dict[str, Any]]:
        """Ranked passages for a question.

        Retrieval is scoped by *workspace*, not by who uploaded the documents.
        The previous `f.user_id = :user_id` clause meant an invited staff member
        retrieved zero chunks and therefore got no answers at all, because the
        rows belong to the owner who uploaded them.
        """
        k = self.DEFAULT_TOP_K if top_k is None else int(top_k)
        use_vector = bool(query_embedding)

        async with self.get_async_session() as session:
            try:
                if workspace_id is not None:
                    # Caller authorized this workspace, so scope purely to it.
                    where_clauses = ["f.workspace_id = :workspace_id"]
                elif accessible_workspace_ids:
                    # Everything in the user's workspaces, plus their own
                    # workspace-less files.
                    where_clauses = [
                        "(f.workspace_id = ANY(:accessible_workspace_ids)"
                        " OR (f.workspace_id IS NULL AND f.user_id = :user_id))"
                    ]
                else:
                    where_clauses = ["f.user_id = :user_id"]

                if file_id is not None:
                    where_clauses.append("f.id = :file_id")
                else:
                    # A document that has been replaced does not answer
                    # questions any more. One clause, applied to both halves below,
                    # because they share where_sql: excluding it from one alone
                    # would let the other bring it back.
                    #
                    # Only when the search is not already scoped to one file.
                    # Asking about a specific document is an explicit request
                    # for that document, superseded or not, and refusing to
                    # read a file the customer named would be a bug.
                    where_clauses.append("f.superseded_by_id IS NULL")

                where_sql = " AND ".join(where_clauses)
                scope = {
                    "user_id": user_id,
                    "workspace_id": workspace_id,
                    "file_id": file_id,
                    "accessible_workspace_ids": list(accessible_workspace_ids or []),
                }
                exact = True
                if use_vector:
                    size = (await session.execute(text(
                        "SELECT COUNT(*) FROM (SELECT 1 FROM chunks c JOIN files f ON f.id = c.file_id WHERE "
                        + where_sql + " LIMIT :most) few"
                    ), {**scope, "most": self.EXACT_UP_TO + 1})).scalar()
                    exact = size <= self.EXACT_UP_TO
                if not exact:
                    # Keep reading the index until enough passages are in scope.
                    # A pgvector older than 0.8 has no such setting; it
                    # searches as it did before.
                    try:
                        async with session.begin_nested():
                            await session.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))
                    except Exception:
                        logger.info("pgvector older than 0.8: the vector index may miss small workspaces")

                sql = text(
                    """
                    WITH scope AS MATERIALIZED (
                      -- How many passages are searched, per set of word rules.
                      -- Every chunk is indexed with its own document's rules
                      -- (chunks.ts_config, from the detected language).
                      SELECT c.ts_config AS cfg, COUNT(*)::float AS n
                      FROM chunks c JOIN files f ON f.id = c.file_id
                      WHERE """ + where_sql + """
                      GROUP BY 1
                    ),
                    words AS MATERIALIZED (
                      -- The question's words under each of those rules.
                      -- cjk_query splits Chinese and Japanese as their pages
                      -- are split (migration 20261214_japanese_words).
                      SELECT s.cfg, s.n, w.lexeme,
                             ('''' || replace(replace(w.lexeme, '\\', '\\\\'), '''', '''''') || '''')::tsquery AS q
                      FROM scope s
                      CROSS JOIN LATERAL unnest(to_tsvector(s.cfg, public.cjk_query(:keywords))) AS w
                    ),
                    hits AS MATERIALIZED (
                      SELECT w.cfg, w.lexeme, c.id AS chunk_id
                      FROM words w
                      JOIN chunks c ON c.tsv @@ w.q AND c.ts_config = w.cfg
                      JOIN files f ON f.id = c.file_id
                      WHERE """ + where_sql + """
                    ),
                    weights AS (
                      SELECT w.cfg, w.lexeme,
                             ln(1 + (w.n - COALESCE(h.df, 0) + 0.5) / (COALESCE(h.df, 0) + 0.5))
                             * CASE WHEN w.lexeme = ANY(CAST(:literals AS text[]))
                                     AND COALESCE(h.df, 0) <= GREATEST(3, :literal_max_share * w.n)
                                    THEN CAST(:literal_boost AS double precision) ELSE 1 END AS weight
                      FROM words w
                      LEFT JOIN (SELECT cfg, lexeme, COUNT(*) AS df FROM hits GROUP BY 1, 2) h
                        ON h.cfg = w.cfg AND h.lexeme = w.lexeme
                    ),
                    by_words AS MATERIALIZED (
                      SELECT h.chunk_id, SUM(g.weight) / MIN(t.total) AS share
                      FROM hits h
                      JOIN weights g ON g.cfg = h.cfg AND g.lexeme = h.lexeme
                      JOIN (SELECT cfg, SUM(weight) AS total FROM weights GROUP BY 1) t ON t.cfg = h.cfg
                      GROUP BY h.chunk_id
                    ),
                    by_meaning AS (""" + ("""
                      SELECT c.id AS chunk_id
                      FROM chunks c
                      JOIN files f ON f.id = c.file_id
                      WHERE """ + where_sql + """
                      ORDER BY (c.embedding <=> CAST(:embedding AS vector))""" + (" + 0" if exact else "") + """
                      LIMIT :candidates""" if use_vector else """
                      -- No query vector (the embedder is down): words alone.
                      -- See api/query/retrieval.py.
                      SELECT NULL::int AS chunk_id WHERE false""") + """
                    ),
                    pool AS (
                      SELECT chunk_id FROM by_meaning
                      UNION
                      (SELECT chunk_id FROM by_words ORDER BY share DESC, chunk_id LIMIT :candidates)
                    )
                    SELECT
                      c.id AS id,
                      c.file_id AS file_id,
                      c.segment_id AS segment_id,
                      COALESCE(c.content, '') AS content,
                      f.file_name AS file_name,
                      f.file_url AS file_url,
                      s.page_number AS page_number,
                      s.meta_data AS meta_data,
                      """ + ("COALESCE(1 - (c.embedding <=> CAST(:embedding AS vector)), 0)" if use_vector else "0") + """
                        + CAST(:word_weight AS double precision) * COALESCE(b.share, 0) AS hybrid_score
                    FROM pool p
                    JOIN chunks c ON c.id = p.chunk_id
                    JOIN files f ON f.id = c.file_id
                    LEFT JOIN by_words b ON b.chunk_id = c.id
                    LEFT JOIN segments s ON s.id = c.segment_id
                    ORDER BY hybrid_score DESC, c.id
                    LIMIT :top_k
                    """
                )

                # pgvector's text input format, not a Python list. asyncpg binds
                # this parameter as text for CAST(... AS vector), so a list is
                # rejected outright with "expected str, got list" and every
                # search raised before touching the index.
                embedding_literal = "[" + ",".join(str(float(x)) for x in (query_embedding or [])) + "]"

                params = {
                    **({"embedding": embedding_literal} if use_vector else {}),
                    "keywords": query,
                    "literals": literal_tokens(query),
                    "literal_boost": self.LITERAL_BOOST,
                    "literal_max_share": self.LITERAL_MAX_SHARE,
                    "word_weight": self.WORD_WEIGHT,
                    "top_k": k,
                    "candidates": max(self.CANDIDATE_POOL, k * 4),
                    **scope,
                }

                result = await session.execute(sql, params)
                rows = result.fetchall()
                out: List[Dict[str, Any]] = []
                for row in rows:
                    out.append({
                        "chunk_id": row.id,
                        "file_id": row.file_id,
                        "segment_id": row.segment_id,
                        "content": row.content,
                        "file_name": row.file_name,
                        "file_url": row.file_url,
                        "page_number": row.page_number,
                        "meta_data": row.meta_data if row.meta_data is not None else {},
                        "hybrid_score": float(row.hybrid_score) if row.hybrid_score is not None else 0.0,
                    })
                return out
            except Exception as e:
                # Raised, not swallowed. This returned [] until 2026-09-29, and
                # [] means "nothing in your documents matches": the agent read
                # it as "not found", searched again, and told the customer
                # their documents did not cover the question, when the truth
                # was that the database had failed. The search box, the Claude
                # connector and document drafting made the same claim. A
                # customer told "try again" retries; one told "your documents
                # don't say this" believes it.
                logger.error(f"Error performing hybrid_search: {e}", exc_info=True)
                raise SearchUnavailable("search failed") from e
