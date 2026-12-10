"""The search contract every engine implements.

WHY THIS EXISTS

Syntext runs on Postgres for the web image, and is meant to run on SQLite for a
desktop app from the same code. The rest of the app should not know which one
answered a question, so search sits behind this one interface. A future engine
(SQLite with FTS5 and sqlite-vec, or a vector database) is a new class here, not
a change to the answer path, the search page, Write, MCP or the agents.

The interface is shaped around what the app needs, not around Postgres: one call
that returns finished, ranked passages. It deliberately does not expose "vector
search" and "keyword search" separately, because every engine does hybrid search
its own way and the fusion belongs inside the engine.

Indexing is not part of it yet. In Postgres, and in SQLite used as the whole
database, the search index lives in the same tables as the documents and updates
with them. Add/remove hooks only matter for an engine that keeps its own copy (a
vector database), and get added with the first such engine, not before.

WHAT EVERY ENGINE MUST GUARANTEE

- Scope is enforced inside the engine. A search scoped to a workspace, to a list
  of accessible workspaces, or to one document returns nothing outside it. This
  is the tenant boundary; the route-level checks decide the scope, the engine
  must never widen it.
- A document that has been replaced (files.superseded_by_id set) does not
  answer, unless the search names that document explicitly.
- query_embedding may be None or empty: search by keywords and identifying
  tokens alone. api/query/retrieval.py passes None when the embedder is down.
- Failure raises SearchUnavailable. An empty list means "nothing matched", and
  the answer path tells the customer their documents do not cover the question,
  so a failed search must never return [].
- Each result is a dict with: chunk_id, file_id, segment_id, content, file_name,
  file_url, page_number, meta_data, hybrid_score. Ordered best first.

Proving a change or a new engine: api/evals/search_parity.py compares ranked
results against a recorded baseline, chunk by chunk.
"""
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional


class SearchUnavailable(RuntimeError):
    """The search could not run. Not the same as a search that found nothing."""


class SearchIndex(ABC):
    """Hybrid search over a company's documents. See the module docstring."""

    @abstractmethod
    async def search(
        self,
        user_id: int,
        query: str,
        query_embedding: Optional[List[float]],
        workspace_id: Optional[int] = None,
        file_id: Optional[int] = None,
        vector_weight: Optional[float] = None,
        bm25_weight: Optional[float] = None,
        top_k: Optional[int] = None,
        accessible_workspace_ids: Optional[List[int]] = None,
    ) -> List[Dict[str, Any]]:
        """Ranked passages for a question, within the given scope."""
