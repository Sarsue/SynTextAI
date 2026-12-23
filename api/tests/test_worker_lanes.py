"""Who the worker serves next, and what it does when the AI service is down.

Found 2026-12-23 by reading the code: with three uploads waiting, a person's own
question was passed over until one finished, because uploads and questions shared
one count. And an outage of a few seconds failed a document for good.
"""
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import text as sql

from api.services import llm_service
from api.workers import worker


@pytest.fixture
async def queue(store, monkeypatch):
    """Adds runs ahead of anything else waiting in this database, and removes them."""
    monkeypatch.setattr(worker, "claimed_runs", {})
    monkeypatch.setattr(worker, "last_turn", {})
    monkeypatch.setattr(worker, "LANES", {"query": 4, "ingest": 1, "addon": 1})
    made = []

    async def add(user_id, run_type="ingest_file", priority=-1000, **payload):
        run_id = await store.agent_run_repo.enqueue_run(
            run_type=run_type, agent_name="test", agent_version=None, payload=payload,
            user_id=user_id, priority=priority)
        made.append(run_id)
        return run_id

    yield add
    async with store.agent_run_repo.get_async_session() as session:
        await session.execute(sql("DELETE FROM agent_runs WHERE id = ANY(:ids)"),
                              {"ids": [uuid.UUID(i) for i in made]})
        await session.commit()


async def _claim(limit=6):
    return [str(run_id) for run_id, _ in await worker.fetch_pending_runs(limit=limit)]


async def test_a_question_does_not_wait_behind_the_same_persons_uploads(queue, tenant):
    uploads = [await queue(tenant.owner) for _ in range(3)]
    assert (await _claim(limit=1)) == uploads[:1]
    question = await queue(tenant.owner, run_type="answer_query", priority=-900)
    claimed = await _claim(limit=1)
    assert claimed == [question]


async def test_only_as_many_uploads_are_claimed_as_can_be_read(queue, tenant):
    """A claimed upload that only waits holds a slot a question could use."""
    uploads = [await queue(tenant.owner) for _ in range(3)]
    claimed = await _claim()
    assert [u for u in uploads if u in claimed] == uploads[:1]


async def test_people_with_documents_waiting_take_turns(queue, tenant):
    other = await tenant.new_user("other")
    first = [await queue(tenant.owner) for _ in range(5)]
    theirs = await queue(other)
    order = []
    for _ in range(3):
        run_id = (await _claim(limit=1))[0]
        order.append(run_id)
        worker.claimed_runs.pop(uuid.UUID(run_id))
    assert order == [first[0], theirs, first[1]]


async def test_a_long_queue_does_not_hide_the_next_person(queue, tenant):
    other = await tenant.new_user("other")
    for _ in range(30):
        await queue(tenant.owner)
    theirs = await queue(other)
    await _claim(limit=1)
    worker.claimed_runs.clear()
    assert await _claim(limit=1) == [theirs]


# --- an outage ------------------------------------------------------------------

async def _document(store, tenant, status="uploaded"):
    ws = await tenant.workspace("Outage")
    file_id = await store.file_repo.add_file(
        user_id=tenant.owner, file_name="manual.pdf", file_url="", file_size_bytes=1, workspace_id=ws)
    await store.file_repo.update_file_status(file_id, status)
    run_id = await store.agent_run_repo.enqueue_run(
        run_type="ingest_file", agent_name="IngestionAgent", agent_version=None,
        payload={"file_id": file_id, "user_id": tenant.owner, "workspace_id": ws, "filename": "manual.pdf",
                 "file_url": "https://documents.syntext.internal/x.pdf", "source_url": None},
        user_id=tenant.owner, workspace_id=ws, file_id=file_id, priority=200)
    return ws, file_id, run_id


async def _run(store, run_id):
    async with store.agent_run_repo.get_async_session() as session:
        return (await session.execute(
            sql("SELECT status, attempts, run_after, payload, locked_by FROM agent_runs WHERE id = :i"),
            {"i": uuid.UUID(run_id)})).mappings().one()


async def test_a_document_waits_out_an_outage_and_fails_only_after_the_last_wait(store, tenant, monkeypatch):
    async def down(**_):
        raise llm_service.ProviderUnavailable("The AI service did not answer: ConnectError")

    monkeypatch.setattr(worker, "process_file_data", down)
    monkeypatch.setattr(worker, "_store", store)
    _, file_id, run_id = await _document(store, tenant)
    for n, delay in enumerate(worker.OUTAGE_DELAYS, 1):
        await worker.process_agent_run(uuid.UUID(run_id))
        run = await _run(store, run_id)
        assert run["status"] == "queued" and run["payload"]["outage_waits"] == n
        assert run["attempts"] == 0, "an outage used up a chance meant for a crash"
        wait = (run["run_after"] - datetime.now(timezone.utc)).total_seconds()
        assert delay - 30 < wait <= delay
        assert (await store.file_repo.get_file_by_id(file_id))["processing_status"] == "uploaded"
    await worker.process_agent_run(uuid.UUID(run_id))
    assert (await _run(store, run_id))["status"] == "failed"
    assert (await store.file_repo.get_file_by_id(file_id))["processing_status"] == "failed"


async def test_a_run_that_is_waiting_is_not_claimed_early(store, queue, tenant):
    run_id = await queue(tenant.owner)
    async with store.agent_run_repo.get_async_session() as session:
        await session.execute(sql("UPDATE agent_runs SET run_after = :t WHERE id = :i"),
                              {"t": datetime.now(timezone.utc) + timedelta(minutes=5), "i": uuid.UUID(run_id)})
        await session.commit()
    assert run_id not in await _claim()


@pytest.mark.parametrize("code, waits", [(503, True), (429, True), (500, True), (401, False), (400, False)])
async def test_only_a_failure_that_can_pass_is_waited_for(monkeypatch, code, waits):
    async def answer(request):
        return httpx.Response(code, request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))

    async def get_client():
        return client

    async def no_sleep(_):
        return None

    monkeypatch.setattr(llm_service, "get_client", get_client)
    monkeypatch.setattr(llm_service.asyncio, "sleep", no_sleep)
    call = llm_service._post_json("https://ai.example/v1", {}, {}, raise_unavailable=True)
    if waits:
        with pytest.raises(llm_service.ProviderUnavailable):
            await call
    else:
        assert await call is None
    # Everyone who did not ask keeps getting None.
    assert await llm_service._post_json("https://ai.example/v1", {}, {}) is None


# --- pressing Try again ---------------------------------------------------------

async def test_a_failed_document_is_read_again_without_a_new_upload(store, tenant, client):
    ws, file_id, first = await _document(store, tenant, status="failed")
    async with store.agent_run_repo.get_async_session() as session:
        await session.execute(sql(
            "UPDATE agent_runs SET status = 'failed', payload = payload || "
            "'{\"outage_waits\": 4, \"source_url\": \"https://youtu.be/abc\"}'::jsonb WHERE id = :i"),
            {"i": uuid.UUID(first)})
        await session.commit()

    outsider = await tenant.new_user("outsider")
    assert (await client.as_(outsider).post(f"/api/v1/files/{file_id}/retry")).status_code in (403, 404)

    res = await client.as_(tenant.owner).post(f"/api/v1/files/{file_id}/retry")
    assert res.status_code == 202, res.text
    assert (await store.file_repo.get_file_by_id(file_id))["processing_status"] == "uploaded"
    async with store.agent_run_repo.get_async_session() as session:
        runs = (await session.execute(
            sql("SELECT payload FROM agent_runs WHERE file_id = :f AND status = 'queued'"),
            {"f": file_id})).mappings().all()
    assert len(runs) == 1
    assert runs[0]["payload"]["source_url"] == "https://youtu.be/abc"
    assert "outage_waits" not in runs[0]["payload"]

    # Pressed twice: the second finds nothing that failed.
    again = await client.as_(tenant.owner).post(f"/api/v1/files/{file_id}/retry")
    assert again.status_code == 409
