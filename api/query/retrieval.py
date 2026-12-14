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

Search compares the question with each passage from the outside: one vector
each, and shared words. A reranker reads the two together, which is slower and
better, so it reads only the passages search found. The order is its score plus
search's own. Both run 0 to about 1.

Why both, and why this is on (2026-12-14). Right page in the first 5 results on
our three sets, and NDCG@10 on ViDoRe V3 HR (api/evals/vidore.py, 1,908
questions):

                                 HVAC    small business   11 languages   ViDoRe
    search alone                 20/20       17/27           44/51        43.8
    reranker's order             18/20       21/27           47/51        52.9
    both scores added            19/20       21/27           48/51        51.9
    and the passage's file name  20/20       21/27           50/51        53.5

Alone the reranker lost the manuals' error codes, which are what search's word
score is for, and a table of codes does not say which machine it is about: its
file name does. Reranking twice before measured as noise (2026-12-09 and
earlier): the old search gave it poor candidates, its order replaced ours, and
98 questions cannot show a difference this size.

It costs about 0.7 s a search and, at $0.025 a million tokens, about $0.0004.
On by default with DeepInfra, the default provider, because it has the model.
RERANK_URL names another address that speaks the same format; RERANK_URL=off
turns it off. A reranker that fails or takes too long leaves search's order.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, List, Optional

from api.core.timing import emit
from api.search import SearchUnavailable
from api.services import llm_service
from api.services.llm_service import _post_json, get_text_embedding

logger = logging.getLogger(__name__)

DEEPINFRA = "https://api.deepinfra.com/"


def _rerank_url() -> str:
    url = (os.getenv("RERANK_URL") or "").strip()
    if url:
        return "" if url.lower() == "off" else url
    if (llm_service.DO_EMBEDDINGS_URL or "").startswith(DEEPINFRA):
        return DEEPINFRA + "v1/inference/Qwen/Qwen3-Reranker-4B"
    return ""


RERANK_URL = _rerank_url()
# Candidates the reranker reads, from which top_k are kept.
RERANK_CANDIDATES = int(os.getenv("RERANK_CANDIDATES", "40"))
# Characters of each candidate the reranker reads. Its input is billed and
# bounded; the start of a passage carries its heading path.
RERANK_CHARS = 2000
# Seconds a search waits for it before going with its own order.
RERANK_WAIT = float(os.getenv("RERANK_WAIT", "8"))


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

    # With its file name: a page of error codes does not say whose codes they are,
    # and "E5 on a Goodman GSZC7" scored the right page 0.06 without, 0.74 with.
    documents = [f"{p.get('file_name') or ''}\n{(p.get('content') or '')[:RERANK_CHARS]}".strip()
                 for p in passages]
    hiding = await privacy.policy()
    if hiding is not None and (hiding.chat or hiding.indexing):
        # Either switch: the reranker may sit with the chat model's provider or
        # with the embedder's. Nothing is read back from it but scores, so
        # details become [CARD], [EMAIL].
        query = privacy.mask_plain(query, hiding)
        documents = [privacy.mask_plain(d, hiding) for d in documents]
    # Read now, not at import: the key may have been entered on the setup page.
    key = os.getenv("RERANK_API_KEY") or llm_service.EMBEDDING_API_KEY
    try:
        body = await asyncio.wait_for(_post_json(
            RERANK_URL,
            {"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            {"queries": [query], "documents": documents},
            attempts=2,
        ), RERANK_WAIT)
    except Exception as e:
        logger.warning({"event": "retrieve.rerank_failed", "error": type(e).__name__})
        emit("retrieve_rerank_failed", error=type(e).__name__)
        return passages
    spent = (body or {}).get("inference_status") or {}
    llm_service.record_usage(RERANK_URL.split("/inference/")[-1], {
        "prompt_tokens": spent.get("tokens_input") or 0, "estimated_cost": spent.get("cost") or 0.0})
    scores = (body or {}).get("scores")
    if not scores or len(scores) != len(passages):
        logger.warning({"event": "retrieve.rerank_failed"})
        return passages
    together = [float(s) + float(p.get("hybrid_score") or 0) for s, p in zip(scores, passages)]
    order = sorted(range(len(passages)), key=lambda i: -together[i])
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
