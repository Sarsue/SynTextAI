"""The query engine: from a question to the passages that answer it, to the answer.

One of Syntext's five modules (ingestion, language, query, device gateway,
operations; Osas, 2026-12-08). Entry points:

    retrieve(...)        passages for a query: embed, search, rerank.
                         Every search in the product goes through it: the
                         agents, the search page, the Claude connector, Write.
    api.agents           the multi-agent answer path that calls retrieve.

A new embedding model, reranker or search engine is a change inside this
module, not in its callers.
"""
from api.query.retrieval import retrieve

__all__ = ["retrieve"]
