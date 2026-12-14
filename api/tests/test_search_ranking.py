"""How passages are ranked: meaning plus the question's telling words.

Runs against the test database. Vectors are made by hand, so each test knows
which passage is close in meaning and which is not.
"""
import uuid

import pytest
from sqlalchemy import text

from api.search.postgres import PostgresSearchIndex

DIM = 1024


def _vec(closeness: float) -> list:
    """A vector with this cosine to QUESTION."""
    return [closeness, (1 - closeness ** 2) ** 0.5] + [0.0] * (DIM - 2)


QUESTION = _vec(1.0)


async def _library(store, tenant, passages):
    """A workspace with one file per (name, closeness, text, word rules)."""
    from api.models.orm_models import Chunk, Segment

    workspace = await tenant.workspace("Ranking " + uuid.uuid4().hex[:6])
    for name, closeness, content, rules in passages:
        file_id = await store.file_repo.add_file(
            user_id=tenant.owner, file_name=name, file_url="", workspace_id=workspace)
        async with store.file_repo.get_async_session() as session:
            segment = Segment(file_id=file_id, page_number=1, content=content)
            session.add(segment)
            await session.flush()
            chunk = Chunk(file_id=file_id, segment_id=segment.id, content=content,
                          embedding=_vec(closeness), content_hash=uuid.uuid4().hex[:12])
            session.add(chunk)
            await session.flush()
            await session.execute(text("UPDATE chunks SET ts_config = CAST(:r AS regconfig) WHERE id = :i"),
                                  {"r": rules, "i": chunk.id})
            await session.commit()
    return workspace


async def _names(store, workspace, query, vector=QUESTION, k=10):
    found = await store.search_index.search(
        user_id=0, query=query, query_embedding=vector, workspace_id=workspace, top_k=k)
    return [f["file_name"] for f in found]


FILLER = [(f"filler{i}", 0.30, f"The report on the labour market, chapter {i}.", "english") for i in range(30)]


@pytest.mark.asyncio
async def test_stray_common_words_do_not_outvote_meaning(store, tenant):
    """A question in another language shares only stray words with the page."""
    ws = await _library(store, tenant, FILLER + [
        ("answer", 0.62, "Wages rose by four percent in hospitality.", "english"),
    ])
    assert (await _names(store, ws, "market report: de combien les salaires ont-ils augmenté ?"))[0] == "answer"


@pytest.mark.asyncio
async def test_a_rare_number_finds_its_page(store, tenant):
    ws = await _library(store, tenant, FILLER + [
        ("chart", 0.40, "Liquid pressure 4350 gives a reading of 58.", "english"),
        ("prose", 0.55, "Liquid pressure and the labour market.", "english"),
    ])
    assert (await _names(store, ws, "what is the reading at liquid pressure 4350"))[0] == "chart"


@pytest.mark.asyncio
async def test_a_number_on_every_page_gets_no_extra_vote(store, tenant):
    """2024 in a question about reports that all say 2024 identifies nothing."""
    years = [(f"y{i}", 0.30, f"In 2024 the report had {i} parts.", "english") for i in range(30)]
    ws = await _library(store, tenant, years + [("answer", 0.60, "Vacancies fell to 2.9 percent.", "english")])
    assert (await _names(store, ws, "how far did vacancies fall in 2024"))[0] == "answer"


@pytest.mark.asyncio
async def test_rarity_is_counted_within_a_language(store, tenant):
    """English words are rare among Spanish pages, which tells us nothing."""
    spanish = [(f"es{i}", 0.2, f"El informe anual del mercado, parte {i}.", "spanish") for i in range(60)]
    ws = await _library(store, tenant, FILLER + spanish + [("answer", 0.45, "Hospitality pays least.", "english")])
    assert (await _names(store, ws, "which sector pays least in the report"))[0] == "answer"


@pytest.mark.asyncio
async def test_without_a_vector_words_alone_rank(store, tenant):
    ws = await _library(store, tenant, FILLER + [("answer", 0.0, "Torque the flare nut to 4350.", "english")])
    assert (await _names(store, ws, "flare nut torque", vector=None))[0] == "answer"


@pytest.mark.asyncio
async def test_quotes_and_backslashes_in_a_question_are_only_text(store, tenant):
    ws = await _library(store, tenant, FILLER)
    assert await _names(store, ws, r"o'brien\'s & report | ! ( ''; drop table") != []


@pytest.mark.asyncio
async def test_a_large_scope_goes_through_the_index(store, tenant, monkeypatch):
    monkeypatch.setattr(PostgresSearchIndex, "EXACT_UP_TO", 5)
    ws = await _library(store, tenant, FILLER + [("answer", 0.9, "Nothing in common.", "english")])
    assert (await _names(store, ws, "salaires"))[0] == "answer"
