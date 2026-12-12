"""Embed, search, rerank: the one way the product finds passages.

WHY ONE STEP

Five places searched, each embedding the query its own way and calling the
search index directly: the agents, the search page, the Claude connector,
Write and the old fallback pipeline. A reranker, a new embedding model or a
keyword fallback would have been five changes that could drift apart. Here
it is one.

KEYWORD ONLY WHEN THE EMBEDDER IS DOWN

The embedding service is an outside call. When it failed, every question
failed with it, although half of search (exact words and identifying tokens)
never needed a vector. Now a failed embedding searches by keywords alone and
says so in the logs. Worse ranking for a while beats "search is unavailable".
A database failure still raises SearchUnavailable: then nothing was searched.

RERANKING

The search fuses three ranked lists by position. It finds the right page
often but not always near the top: on the multilingual set, top 25 found 48
of 51 questions' pages, top 5 only 43 (2026-12-06). A reranker reads the
query and each candidate together and orders them by how well the passage
answers it. Off unless RERANK_URL is set: a self-hosted install with no
reranker keeps the fused order.

    RERANK_URL=https://api.deepinfra.com/v1/inference/Qwen/Qwen3-Reranker-4B
    RERANK_API_KEY=...   (defaults to the embedding key)
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, List, Optional

from api.core.timing import emit
from api.search import SearchUnavailable
from api.services.llm_service import EMBEDDING_API_KEY, _post_json, get_text_embedding

logger = logging.getLogger(__name__)

RERANK_URL = os.getenv("RERANK_URL", "").strip()
RERANK_API_KEY = os.getenv("RERANK_API_KEY") or EMBEDDING_API_KEY
# Candidates the reranker reads, from which top_k are kept.
RERANK_CANDIDATES = int(os.getenv("RERANK_CANDIDATES", "20"))
# Characters of each candidate the reranker reads. Its input is billed and
# bounded; the start of a passage carries its heading path.
RERANK_CHARS = 2000


# Seconds a search waits for the question's embedding before it goes by exact
# words alone. It normally takes well under one. The HTTP client allows 180,
# which suits ingestion; here one silent call used up the whole 30 s a question
# has, 7 of 31 times in a benchmark pass on 2026-12-11.
EMBED_WAIT = float(os.getenv("QUERY_EMBED_WAIT", "8"))


async def _embed(query: str) -> Optional[List[float]]:
    try:
        emb = await asyncio.wait_for(get_text_embedding(query), EMBED_WAIT)
    except Exception as e:
        logger.warning({"event": "retrieve.keyword_only", "error": type(e).__name__})
        emit("retrieve_keyword_only", error=type(e).__name__)
        return None
    return emb or None


async def rerank(query: str, passages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The same passages, best answer first. Unchanged if the reranker fails."""
    if not RERANK_URL or len(passages) < 2:
        return passages
    from api import privacy

    documents = [(p.get("content") or "")[:RERANK_CHARS] for p in passages]
    hiding = await privacy.policy()
    if hiding is not None and hiding.chat:
        # Question time: the same switch as the chat model. Nothing is read
        # back from a reranker but scores, so details become [CARD], [EMAIL].
        query = privacy.mask_plain(query, hiding)
        documents = [privacy.mask_plain(d, hiding) for d in documents]
    body = await _post_json(
        RERANK_URL,
        {"Content-Type": "application/json", "Authorization": f"Bearer {RERANK_API_KEY}"},
        {"queries": [query], "documents": documents},
        attempts=2,
    )
    scores = (body or {}).get("scores")
    if not scores or len(scores) != len(passages):
        logger.warning({"event": "retrieve.rerank_failed"})
        return passages
    order = sorted(range(len(passages)), key=lambda i: -float(scores[i]))
    out = []
    for i in order:
        p = dict(passages[i])
        p["rerank_score"] = float(scores[i])
        out.append(p)
    return out


async def retrieve(
    store: Any,
    *,
    query: str,
    user_id: int,
    top_k: int,
    workspace_id: Optional[int] = None,
    file_id: Optional[int] = None,
    accessible_workspace_ids: Optional[List[int]] = None,
) -> List[Dict[str, Any]]:
    """Ranked passages for `query` within the given scope, best first.

    Raises SearchUnavailable when nothing could be searched."""
    emb = await _embed(query)
    pool = max(top_k, RERANK_CANDIDATES) if RERANK_URL else top_k
    try:
        found = await store.search_index.search(
            user_id=user_id,
            query=query,
            query_embedding=emb,
            workspace_id=workspace_id,
            file_id=file_id,
            top_k=pool,
            accessible_workspace_ids=accessible_workspace_ids,
        ) or []
    except SearchUnavailable:
        raise
    except Exception as e:
        raise SearchUnavailable(str(e)[:200]) from e
    if RERANK_URL:
        found = await rerank(query, found)
    return found[:top_k]
