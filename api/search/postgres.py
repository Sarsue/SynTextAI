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

from ..language.languages import all_postgres_configs
from ..repositories.async_base_repository import AsyncBaseRepository
from .base import SearchIndex, SearchUnavailable

logger = logging.getLogger(__name__)


# Tokens that identify an answer rather than describe it: numbers, error codes,
# model designations, fractions.
#
# WHY THIS EXISTS, MEASURED 2026-08-14
#
# The text arm ranks with ts_rank_cd, which scores COVER DENSITY -- how tightly
# the query's words cluster in a chunk -- and has no inverse document frequency.
# It is not BM25, despite what the code called it. BM25's defining property is
# that a rare term counts for more than a common one, and Postgres full-text
# ranking does not do that at all.
#
# On the HVAC corpus, 1,528 chunks, for the question "liquid pressure is 251
# psig and subcooling is 10 degrees":
#
#     251            3 chunks      <- the discriminator
#     degrees        9
#     subcooling    29
#     psig          49
#     liquid       123
#     pressure     196
#     temperature  215
#
# All weighted equally, so eight chunks thick with "liquid pressure temperature"
# outranked the single chunk in the corpus containing 251, and NONE of those
# eight contained it. Every failing benchmark question had this shape: 4350 in 1
# chunk, 670 in 1, E4 in 2, F8 in 3, 335 in 3, 1600 in 5.
#
# Ranking by the rare token alone puts the right page first. So this arm exists
# to give those tokens a vote of their own, rather than trying to teach
# ts_rank_cd about rarity, which it has no mechanism for.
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
    """Hybrid search in Postgres: three ranked arms fused by position."""

    DEFAULT_VECTOR_WEIGHT = 0.7
    DEFAULT_BM25_WEIGHT = 0.3
    # Equal to the vector arm, because when a question carries an identifying
    # token that token IS the answer's address: 4350 appears in one chunk of
    # 1,528, E4 in two. Measured 2026-08-14.
    DEFAULT_LITERAL_WEIGHT = float(os.getenv("LITERAL_WEIGHT", "0.7"))
    DEFAULT_TOP_K = 10
    # How deep each of the two searches goes before the results are fused. Has
    # to exceed top_k by enough that a chunk ranked well by one search and
    # poorly by the other still survives to be fused.
    CANDIDATE_POOL = 100

    async def search(
        self,
        user_id: int,
        query: str,
        query_embedding: List[float],
        workspace_id: Optional[int] = None,
        file_id: Optional[int] = None,
        vector_weight: float = None,
        bm25_weight: float = None,
        top_k: int = None,
        accessible_workspace_ids: Optional[List[int]] = None,
    ) -> List[Dict[str, Any]]:
        """Hybrid search combining vector similarity and BM25 in Postgres.

        Retrieval is scoped by *workspace*, not by who uploaded the documents.
        The previous `f.user_id = :user_id` clause meant an invited staff member
        retrieved zero chunks and therefore got no answers at all, because the
        rows belong to the owner who uploaded them.

        Returns a list of { chunk_id, file_id, content, hybrid_score }.
        """
        vw = self.DEFAULT_VECTOR_WEIGHT if vector_weight is None else float(vector_weight)
        bw = self.DEFAULT_BM25_WEIGHT if bm25_weight is None else float(bm25_weight)
        lw = self.DEFAULT_LITERAL_WEIGHT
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
                    # questions any more. One clause, applied to all three arms
                    # below, because they share where_sql: excluding it in the
                    # vector arm alone would let the keyword arm resurrect it.
                    #
                    # Only when the search is not already scoped to one file.
                    # Asking about a specific document is an explicit request
                    # for that document, superseded or not, and refusing to
                    # read a file the customer named would be a bug.
                    where_clauses.append("f.superseded_by_id IS NULL")

                where_sql = " AND ".join(where_clauses)
                sql = text(
                    """
                    WITH kw AS (
                      SELECT cfg::regconfig AS cfg,
                             REPLACE(
                               -- cjk_pairs: Chinese split into two-character
                               -- pairs, as the index is (migration
                               -- 20261205_cjk_pairs); other text unchanged.
                               plainto_tsquery(cfg::regconfig, public.cjk_pairs(:keywords))::text, ' & ', ' | '
                             )::tsquery AS kw
                      FROM unnest(CAST(:configs AS text[])) AS cfg
                    ),
                    query AS (
                      SELECT
                        """ + ("CAST(:embedding AS vector)" if use_vector else "NULL::vector") + """ AS embedding,
                        -- 'english' stems and drops stopwords; 'simple' did
                        -- neither, so "what goes in an executive summary"
                        -- became 'what'&'goes'&'in'&'an'&'executive'&'summary'
                        -- and matched zero rows in the whole workspace. The
                        -- replace turns the AND that plainto_tsquery builds
                        -- into an OR, so a question ranks by how many of its
                        -- terms a page contains instead of needing all of them.
                        --
                        -- Every chunk is indexed with its document's own word
                        -- rules (chunks.ts_config, set from the detected
                        -- language), so the question is parsed once per set of
                        -- rules (kw below) and each chunk is matched by its
                        -- own. This is the OR of all of them: one constant
                        -- query the GIN index can narrow by before the exact,
                        -- per-chunk match.
                        (SELECT string_agg(kw::text, ' | ')::tsquery
                           FROM kw WHERE kw::text <> '') AS keywords,
                        -- An empty string is not a valid tsquery, so an
                        -- unmatchable placeholder stands in when a question has
                        -- no identifying tokens; :has_literals gates the arm.
                        CAST(:literals AS tsquery) AS literals
                    ),
                    -- Two searches, each in the shape its index can answer,
                    -- rather than one blended expression no index can.
                    --
                    -- The previous version ordered by
                    --   0.7 * (1 - cosine) + 0.3 * ts_rank_cd(...)
                    -- which is not a distance, so Postgres had no choice but to
                    -- scan every chunk in the workspace, recompute to_tsvector
                    -- over text that had not changed since upload, and sort the
                    -- lot: 171ms for 316 chunks, and linear from there.
                    vec AS (""" + ("""
                      SELECT c.id AS chunk_id,
                             ROW_NUMBER() OVER (ORDER BY c.embedding <=> q.embedding) AS rank
                      FROM chunks c
                      JOIN files f ON f.id = c.file_id
                      CROSS JOIN query q
                      WHERE """ + where_sql + """
                      ORDER BY c.embedding <=> q.embedding
                      LIMIT :candidates""" if use_vector else """
                      -- No query vector (the embedder is down): keywords and
                      -- identifying tokens only. See api/query/retrieval.py.
                      SELECT NULL::int AS chunk_id, NULL::bigint AS rank WHERE false""") + """
                    ),
                    -- The identifying tokens, given a vote of their own.
                    -- ts_rank_cd has no IDF, so in the text arm "251" counts
                    -- exactly as much as "temperature"; here only the rare
                    -- tokens are searched, so a chunk containing them cannot
                    -- be outranked by one merely dense in ordinary words.
                    lit AS (
                      SELECT c.id AS chunk_id,
                             ROW_NUMBER() OVER (
                               ORDER BY ts_rank_cd(c.tsv, q.literals, 32) DESC
                             ) AS rank
                      FROM chunks c
                      JOIN files f ON f.id = c.file_id
                      CROSS JOIN query q
                      WHERE """ + where_sql + """ AND :has_literals
                        AND c.tsv @@ q.literals
                      ORDER BY ts_rank_cd(c.tsv, q.literals, 32) DESC
                      LIMIT :candidates
                    ),
                    -- Ranked on the chunk, like the other two arms. This used
                    -- to join `segments` and then rank `c.tsv` anyway, left
                    -- over from when the text arm read `s.tsv`. The join
                    -- decided nothing: every chunk has a segment, checked
                    -- 2026-08-15 across 2,633 rows, so it only cost work.
                    --
                    -- Measured 2026-12-05 on the multilingual benchmark's 44
                    -- questions, this arm alone: the answer page in its top 10
                    -- for 27, against 17 when every document and question went
                    -- through English rules. English-only workspaces are
                    -- unchanged: their chunks all carry 'english'.
                    txt AS (
                      SELECT c.id AS chunk_id,
                             ROW_NUMBER() OVER (
                               ORDER BY ts_rank_cd(c.tsv, kw.kw, 32) DESC
                             ) AS rank
                      FROM chunks c
                      JOIN files f ON f.id = c.file_id
                      CROSS JOIN query q
                      JOIN kw ON kw.cfg = c.ts_config
                      WHERE """ + where_sql + """ AND c.tsv @@ q.keywords AND c.tsv @@ kw.kw
                      ORDER BY ts_rank_cd(c.tsv, kw.kw, 32) DESC
                      LIMIT :candidates
                    ),
                    -- Reciprocal rank fusion. Ranks are comparable across the
                    -- two lists in a way the raw scores never were: a cosine
                    -- similarity and a ts_rank_cd share no scale, and the old
                    -- 0.7/0.3 blend of them was arithmetic on incomparable
                    -- units. Position is the only thing both lists agree on.
                    -- The constant 60 is the usual one; it stops the top result
                    -- of either list dominating the other outright.
                    fused AS (
                      SELECT chunk_id, SUM(weight / (60 + rank)) AS hybrid_score
                      FROM (
                        -- Cast explicitly: asyncpg sends a bare parameter as
                        -- text, and "text / bigint" is not an operator, so the
                        -- fusion failed at runtime while working fine in psql
                        -- where the same expression had a literal in it.
                        SELECT chunk_id, rank,
                               CAST(:vector_weight AS double precision) AS weight FROM vec
                        UNION ALL
                        SELECT chunk_id, rank,
                               CAST(:bm25_weight AS double precision) AS weight FROM txt
                        UNION ALL
                        SELECT chunk_id, rank,
                               CAST(:literal_weight AS double precision) AS weight FROM lit
                      ) ranked
                      GROUP BY chunk_id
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
                      fused.hybrid_score AS hybrid_score
                    FROM fused
                    JOIN chunks c ON c.id = fused.chunk_id
                    JOIN files f ON f.id = c.file_id
                    LEFT JOIN segments s ON s.id = c.segment_id
                    ORDER BY fused.hybrid_score DESC
                    LIMIT :top_k
                    """
                )

                # pgvector's text input format, not a Python list. asyncpg binds
                # this parameter as text for CAST(... AS vector), so a list is
                # rejected outright with "expected str, got list" and every
                # search raised before touching the index.
                embedding_literal = "[" + ",".join(str(float(x)) for x in (query_embedding or [])) + "]"

                tokens = literal_tokens(query)
                params = {
                    "literals": " | ".join(tokens) if tokens else "zzzznomatchzzzz",
                    "has_literals": bool(tokens),
                    "literal_weight": lw,
                    **({"embedding": embedding_literal} if use_vector else {}),
                    "keywords": query,
                    "configs": list(all_postgres_configs()),
                    "vector_weight": vw,
                    "bm25_weight": bw,
                    "top_k": k,
                    "candidates": max(self.CANDIDATE_POOL, k * 4),
                    "user_id": user_id,
                    "workspace_id": workspace_id,
                    "file_id": file_id,
                    "accessible_workspace_ids": list(accessible_workspace_ids or []),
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
