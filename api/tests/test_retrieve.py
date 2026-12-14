"""api/query/retrieval.py: one search step, keyword-only when the embedder is down.

The fallback exists so an outage at the embedding provider does not become an
outage of the whole product: exact words and identifying tokens never needed a
vector. What is asserted:

  - with the embedder failing, retrieve still finds the page by its words,
    through the real Postgres query (the vector arm switched off, not erroring)
  - a database failure still raises SearchUnavailable, never []
  - the reranker reorders, and a failed reranker keeps the fused order
"""
import uuid

import pytest
import pytest_asyncio

from api.query import retrieval as R
from api.search import SearchUnavailable

pytestmark = pytest.mark.asyncio(loop_scope="session")

DIM = 1024


@pytest_asyncio.fixture(loop_scope="session")
async def corpus(store, tenant):
    from api.models.orm_models import Chunk, Segment

    workspace_id = await tenant.workspace("Keyword fallback")

    async def add(name, content):
        file_id = await store.file_repo.add_file(
            user_id=tenant.owner, file_name=name, file_url="", workspace_id=workspace_id,
        )
        async with store.file_repo.get_async_session() as session:
            seg = Segment(file_id=file_id, page_number=1, content=content)
            session.add(seg)
            await session.commit()
            session.add(Chunk(
                file_id=file_id, segment_id=seg.id, content=content,
                embedding=[0.05] * DIM, content_hash="h-" + uuid.uuid4().hex[:8],
            ))
            await session.commit()
        return file_id

    target = await add(f"futa-{uuid.uuid4().hex[:6]}.pdf",
                       "The FUTA tax rate is 6.0% of the first $7,000 paid to each employee.")
    other = await add(f"leave-{uuid.uuid4().hex[:6]}.pdf",
                      "Employees accrue annual leave at two days per month of service.")
    return {"workspace_id": workspace_id, "target": target, "other": other}


async def test_a_failed_embedder_still_finds_the_page_by_its_words(store, tenant, corpus, monkeypatch):
    async def down(text):
        raise ConnectionError("embedding provider is down")
    monkeypatch.setattr(R, "get_text_embedding", down)
    monkeypatch.setattr(R, "RERANK_URL", "")

    hits = await R.retrieve(
        store, query="what is the FUTA tax rate", user_id=tenant.owner,
        workspace_id=corpus["workspace_id"], top_k=5,
    )
    assert hits, "keyword-only search returned nothing"
    assert hits[0]["file_id"] == corpus["target"]


async def test_the_search_index_takes_no_vector(store, tenant, corpus):
    """The contract, below retrieve: None is keyword-only, not an error."""
    hits = await store.search_index.search(
        user_id=tenant.owner, query="annual leave days per month",
        query_embedding=None, workspace_id=corpus["workspace_id"], top_k=5,
    )
    assert hits and hits[0]["file_id"] == corpus["other"]


async def test_a_database_failure_is_still_an_outage(store, tenant, monkeypatch):
    async def embed(text):
        return [0.05] * DIM

    async def broken(**kwargs):
        raise RuntimeError("connection reset")
    monkeypatch.setattr(R, "get_text_embedding", embed)
    monkeypatch.setattr(store.search_index, "search", broken)
    with pytest.raises(SearchUnavailable):
        await R.retrieve(store, query="anything", user_id=tenant.owner, top_k=5)


async def test_the_reranker_orders_and_trims(store, tenant, monkeypatch):
    fused = [{"chunk_id": i, "content": f"passage {i}"} for i in range(6)]
    seen = {}

    async def embed(text):
        return [0.05] * DIM

    async def search(**kwargs):
        seen["top_k"] = kwargs["top_k"]
        return list(fused)

    async def post(url, headers, payload, attempts=3, accept=None):
        # Scores the last passage highest.
        return {"scores": [i / 10 for i in range(len(payload["documents"]))]}

    monkeypatch.setattr(R, "get_text_embedding", embed)
    monkeypatch.setattr(store.search_index, "search", search)
    monkeypatch.setattr(R, "RERANK_URL", "http://reranker.test")
    monkeypatch.setattr(R, "_post_json", post)

    hits = await R.retrieve(store, query="q", user_id=tenant.owner, top_k=3)
    assert seen["top_k"] == R.RERANK_CANDIDATES, "the reranker should read more than it keeps"
    assert [h["chunk_id"] for h in hits] == [5, 4, 3]


async def test_a_failed_reranker_keeps_the_fused_order(store, tenant, monkeypatch):
    fused = [{"chunk_id": i, "content": f"passage {i}"} for i in range(6)]

    async def embed(text):
        return [0.05] * DIM

    async def search(**kwargs):
        return list(fused)

    async def post(url, headers, payload, attempts=3, accept=None):
        return None

    monkeypatch.setattr(R, "get_text_embedding", embed)
    monkeypatch.setattr(store.search_index, "search", search)
    monkeypatch.setattr(R, "RERANK_URL", "http://reranker.test")
    monkeypatch.setattr(R, "_post_json", post)

    hits = await R.retrieve(store, query="q", user_id=tenant.owner, top_k=3)
    assert [h["chunk_id"] for h in hits] == [0, 1, 2]


async def test_the_rerankers_score_is_added_to_searchs_own(store, tenant, monkeypatch):
    """An error code search is sure of survives a reranker that slightly prefers prose."""
    async def post(url, headers, payload, attempts=3, accept=None):
        return {"scores": [0.60, 0.70, 0.10]}

    monkeypatch.setattr(R, "RERANK_URL", "http://reranker.test")
    monkeypatch.setattr(R, "_post_json", post)
    hits = await R.rerank("E4", [
        {"chunk_id": "code", "content": "E4", "hybrid_score": 0.9},
        {"chunk_id": "prose", "content": "errors in general", "hybrid_score": 0.6},
        {"chunk_id": "other", "content": "warranty", "hybrid_score": 0.7},
    ])
    assert [h["chunk_id"] for h in hits] == ["code", "prose", "other"]


async def test_a_slow_reranker_does_not_hold_up_the_answer(store, tenant, monkeypatch):
    import asyncio

    async def post(url, headers, payload, attempts=3, accept=None):
        await asyncio.sleep(30)

    monkeypatch.setattr(R, "RERANK_URL", "http://reranker.test")
    monkeypatch.setattr(R, "RERANK_WAIT", 0.05)
    monkeypatch.setattr(R, "_post_json", post)
    passages = [{"chunk_id": i, "content": str(i)} for i in range(3)]
    assert await R.rerank("q", passages) == passages


def test_reranking_is_on_where_the_default_provider_has_the_model(monkeypatch):
    monkeypatch.delenv("RERANK_URL", raising=False)
    monkeypatch.setattr(R.llm_service, "DO_EMBEDDINGS_URL", "https://api.deepinfra.com/v1/openai")
    assert R._rerank_url().endswith("Qwen3-Reranker-4B")
    monkeypatch.setattr(R.llm_service, "DO_EMBEDDINGS_URL", "http://ollama:11434/v1")
    assert R._rerank_url() == "", "nothing leaves an install that runs its own models"
    monkeypatch.setenv("RERANK_URL", "off")
    assert R._rerank_url() == ""
