"""Add-on jobs (api/addon/jobs.py) keep every promise in the step 3 plan.

Jobs are started through the toolbox and run with run_job, the function the
worker calls, against the real test database. The worker's own lane check is
tested on fetch_pending_runs.
"""
import asyncio
import json
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from api import addon
from api.addon import jobs

pytestmark = pytest.mark.asyncio(loop_scope="session")

NAME = "jobtest"
calls = {}


def _ctx(store, user_id, device=None):
    return addon.Context(user_id=user_id, language="French", device=device or addon.Device(), store=store)


async def _document(store, owner, workspace_id, name, text_):
    file_id = await store.file_repo.add_file(user_id=owner, file_name=name, file_url="", workspace_id=workspace_id)
    async with store.file_repo.get_async_session() as session:
        async with session.begin():
            await session.execute(
                text("INSERT INTO segments (file_id, page_number, content) VALUES (:f, 1, :c)"),
                {"f": file_id, "c": text_})
    return file_id


async def _drafts_by(store, workspace_id, marker):
    async with store.file_repo.get_async_session() as session:
        return (await session.execute(
            text("SELECT count(*) FROM generated_documents WHERE workspace_id = :w AND prompt = :p"),
            {"w": workspace_id, "p": f"Made by {marker}"})).scalar()


async def _run_row(store, job_id):
    async with store.agent_run_repo.get_async_session() as session:
        return (await session.execute(
            text("SELECT status, attempts, run_after, result FROM agent_runs WHERE id = :i"),
            {"i": job_id})).mappings().first()


# --- The jobs these tests run -----------------------------------------------

@addon.job(NAME, "summarise", needs=addon.UPLOAD)
async def summarise(job: addon.Job, inputs):
    pages = await addon.documents.pages(job, inputs["file_id"])
    await job.progress(1, 2, "Reading")
    await addon.results.save_draft(job, job.workspace_id, title="Summary",
                                   content=pages[0]["text"].upper(), made_by="jobtest summarise")
    await job.progress(2, 2, "Saved")
    calls["summarise"] = {"device": job.device.kind, "language": job.language}


@addon.job(NAME, "slow", needs=addon.UPLOAD)
async def slow(job: addon.Job, inputs):
    await addon.results.save_draft(job, job.workspace_id, title="Partial", content="half", made_by="jobtest slow")
    for n in range(200):
        await job.progress(n, 200, f"Step {n}")
        await asyncio.sleep(0.05)


@addon.job(NAME, "too_long", needs=addon.UPLOAD, time_limit=1)
async def too_long(job: addon.Job, inputs):
    await addon.results.save_draft(job, job.workspace_id, title="Partial", content="half", made_by="jobtest long")
    await asyncio.sleep(5)


@addon.job(NAME, "flaky", needs=addon.UPLOAD)
async def flaky(job: addon.Job, inputs):
    await addon.results.save_draft(job, job.workspace_id, title="Result", content="once", made_by="jobtest flaky")
    calls["flaky"] = calls.get("flaky", 0) + 1
    if calls["flaky"] == 1:
        raise HTTPException(status_code=503, detail="The AI model did not answer.")


@addon.job(NAME, "refused", needs=addon.UPLOAD)
async def refused(job: addon.Job, inputs):
    await addon.documents.pages(job, inputs["file_id"])


@addon.job(NAME, "reader", needs=addon.READ)
async def reader(job: addon.Job, inputs):
    await addon.documents.pages(job, inputs["file_id"])
    await calls["reader_hook"]()  # the test removes the person here
    await addon.documents.pages(job, inputs["file_id"])


# --- The promises -------------------------------------------------------------

async def test_a_job_runs_reports_progress_and_saves_its_result(store, tenant):
    ws = await tenant.workspace("Jobs")
    file_id = await _document(store, tenant.owner, ws, "a.md", "valves")
    ctx = _ctx(store, tenant.owner, addon.Device(kind="phone", installed=True, width=390))

    job_id = await addon.jobs.start(ctx, NAME, "summarise", ws, {"file_id": file_id})
    assert (await addon.jobs.get(ctx, job_id))["status"] == "waiting"
    assert await jobs.run_job(store, job_id) == "succeeded"

    done = await addon.jobs.get(ctx, job_id)
    assert done["status"] == "done"
    assert done["progress"] == {"done": 2, "total": 2, "message": "Saved"}
    assert [o["kind"] for o in done["outputs"]] == ["draft"]
    assert calls["summarise"] == {"device": "phone", "language": "French"}
    assert await _drafts_by(store, ws, "jobtest summarise") == 1


async def test_permission_is_checked_to_start_and_to_see(store, tenant):
    ws = await tenant.workspace("Guarded")
    other = await tenant.workspace("Elsewhere")
    file_id = await _document(store, tenant.owner, ws, "b.md", "x")
    staff = await tenant.member("reader", scope="workspace", workspaces=[ws])
    outsider = await tenant.member("outsider", scope="workspace", workspaces=[other])

    with pytest.raises(HTTPException) as refused_:
        await addon.jobs.start(_ctx(store, staff), NAME, "summarise", ws, {"file_id": file_id})
    assert refused_.value.status_code == 403  # staff may read, not upload

    job_id = await addon.jobs.start(_ctx(store, tenant.owner), NAME, "summarise", ws, {"file_id": file_id})
    assert (await addon.jobs.get(_ctx(store, staff), job_id))["status"] == "waiting"
    with pytest.raises(HTTPException) as hidden:
        await addon.jobs.get(_ctx(store, outsider), job_id)
    assert hidden.value.status_code == 404
    with pytest.raises(HTTPException) as not_theirs:
        await addon.jobs.stop(_ctx(store, staff), job_id)
    assert not_theirs.value.status_code == 403
    with pytest.raises(HTTPException) as nonsense:
        await addon.jobs.get(_ctx(store, tenant.owner), "not-a-job")
    assert nonsense.value.status_code == 404


async def test_stop_before_it_starts_means_it_never_runs(store, tenant):
    ws = await tenant.workspace("Stopped early")
    ctx = _ctx(store, tenant.owner)
    job_id = await addon.jobs.start(ctx, NAME, "slow", ws, {})
    assert (await addon.jobs.stop(ctx, job_id))["status"] == "stopped"
    assert (await _run_row(store, job_id))["status"] == "cancelled"
    assert await jobs.run_job(store, job_id) == "cancelled"
    assert await _drafts_by(store, ws, "jobtest slow") == 0


async def test_stop_while_running_ends_it_and_removes_what_it_made(store, tenant):
    ws = await tenant.workspace("Stopped midway")
    ctx = _ctx(store, tenant.owner)
    job_id = await addon.jobs.start(ctx, NAME, "slow", ws, {})
    async with store.agent_run_repo.get_async_session() as session:  # what the worker's claim does
        await session.execute(text("UPDATE agent_runs SET status = 'running' WHERE id = :i"), {"i": job_id})
        await session.commit()
    running = asyncio.create_task(jobs.run_job(store, job_id))
    for _ in range(100):
        await asyncio.sleep(0.05)
        if await _drafts_by(store, ws, "jobtest slow") == 1:
            break
    assert (await addon.jobs.stop(ctx, job_id))["stopping"] is True
    assert await asyncio.wait_for(running, timeout=10) == "cancelled"
    assert (await addon.jobs.get(ctx, job_id))["status"] == "stopped"
    assert await _drafts_by(store, ws, "jobtest slow") == 0


async def test_a_job_past_its_time_limit_is_stopped_and_cleaned_up(store, tenant):
    ws = await tenant.workspace("Too long")
    ctx = _ctx(store, tenant.owner)
    job_id = await addon.jobs.start(ctx, NAME, "too_long", ws, {})
    assert await jobs.run_job(store, job_id) == "failed"
    failed = await addon.jobs.get(ctx, job_id)
    assert failed["error"] == "It took too long and was stopped."
    assert await _drafts_by(store, ws, "jobtest long") == 0


async def test_a_retry_leaves_exactly_one_result(store, tenant):
    ws = await tenant.workspace("Flaky")
    ctx = _ctx(store, tenant.owner)
    calls.pop("flaky", None)
    job_id = await addon.jobs.start(ctx, NAME, "flaky", ws, {})

    assert await jobs.run_job(store, job_id) == "queued"
    row = await _run_row(store, job_id)
    assert row["status"] == "queued" and row["attempts"] == 1 and row["run_after"] is not None
    assert await _drafts_by(store, ws, "jobtest flaky") == 0  # the failed attempt's draft is gone

    assert await jobs.run_job(store, job_id) == "succeeded"
    assert await _drafts_by(store, ws, "jobtest flaky") == 1


async def test_an_attempt_cut_short_by_a_crash_leaves_no_second_copy(store, tenant):
    # The worker died after saving: the sweeper requeues the run, and the next
    # attempt must start by removing what the dead one saved.
    ws = await tenant.workspace("Crashed")
    ctx = _ctx(store, tenant.owner)
    file_id = await _document(store, tenant.owner, ws, "c.md", "pumps")
    job_id = await addon.jobs.start(ctx, NAME, "summarise", ws, {"file_id": file_id})
    orphan = await store.draft_repo.create(workspace_id=ws, created_by=tenant.owner, title="Summary",
                                           prompt="Made by jobtest summarise", content="PUMPS")
    await jobs._merge(store, job_id, {"outputs": [{"kind": "draft", "id": orphan["id"]}]})

    assert await jobs.run_job(store, job_id) == "succeeded"
    assert await _drafts_by(store, ws, "jobtest summarise") == 1
    assert await store.draft_repo.get(orphan["id"]) is None


async def test_permission_is_checked_again_when_it_runs_and_a_refusal_is_never_retried(store, tenant):
    ws = await tenant.workspace("Refusal")
    file_id = await _document(store, tenant.owner, ws, "r.md", "x")
    staff = await tenant.member("reader2", scope="workspace", workspaces=[ws])
    job_id = await addon.jobs.start(_ctx(store, tenant.owner), NAME, "refused", ws, {"file_id": file_id})
    # By the time it runs, the person behind it may only read: the job needs upload.
    async with store.agent_run_repo.get_async_session() as session:
        await session.execute(text("UPDATE agent_runs SET user_id = :u WHERE id = :i"), {"u": staff, "i": job_id})
        await session.commit()

    assert await jobs.run_job(store, job_id) == "failed"
    row = await _run_row(store, job_id)
    assert row["status"] == "failed" and row["attempts"] == 0


async def test_someone_removed_midway_stops_their_job(store, tenant):
    ws = await tenant.workspace("Leaver")
    file_id = await _document(store, tenant.owner, ws, "d.md", "x")
    staff = await tenant.member("leaver", scope="workspace", workspaces=[ws])
    job_id = await addon.jobs.start(_ctx(store, staff), NAME, "reader", ws, {"file_id": file_id})

    async def remove():
        await store.org_repo.set_member_access(tenant.org, staff, "workspace", [])

    calls["reader_hook"] = remove
    assert await jobs.run_job(store, job_id) == "failed"
    row = await _run_row(store, job_id)
    assert row["status"] == "failed" and row["attempts"] == 0
    assert row["result"]["error"] == "No such document"


async def test_one_person_cannot_queue_without_limit(store, tenant):
    ws = await tenant.workspace("Busy")
    ctx = _ctx(store, tenant.owner)
    for _ in range(jobs.MAX_WAITING_PER_PERSON):
        await addon.jobs.start(ctx, NAME, "slow", ws, {})
    with pytest.raises(HTTPException) as busy:
        await addon.jobs.start(ctx, NAME, "slow", ws, {})
    assert busy.value.status_code == 429
    async with store.agent_run_repo.get_async_session() as session:
        await session.execute(text("DELETE FROM agent_runs WHERE user_id = :u AND run_type = 'addon_job'"),
                              {"u": tenant.owner})
        await session.commit()


async def test_an_uninstalled_tool_fails_plainly(store, tenant):
    ws = await tenant.workspace("Gone")
    run_id = await store.agent_run_repo.enqueue_run(
        run_type=jobs.RUN_TYPE, agent_name="addon:gone", agent_version=None,
        payload={"addon": "gone", "job": "nope", "inputs": {}}, user_id=tenant.owner, workspace_id=ws)
    assert await jobs.run_job(store, run_id) == "failed"
    assert (await _run_row(store, run_id))["result"]["error"] == "That tool is not installed on this server any more."


# --- Events -------------------------------------------------------------------

async def test_events_act_as_the_person_and_never_break_the_action(store, tenant, client):
    seen = []

    @addon.on_document_ready(NAME)
    async def ready(ctx, document):
        seen.append(("ready", ctx.user_id, document["name"]))

    @addon.on_document_deleted(NAME)
    async def deleted(ctx, document):
        seen.append(("deleted", ctx.user_id, document["name"]))

    @addon.on_document_deleted(NAME)
    async def broken(ctx, document):
        raise RuntimeError("a buggy add-on")

    try:
        ws = await tenant.workspace("Events")
        file_id = await _document(store, tenant.owner, ws, "e.md", "x")
        await jobs.document_ready(store, user_id=tenant.owner, file_id=file_id)
        res = await client.as_(tenant.owner).delete(f"/api/v1/files/{file_id}")
        assert res.status_code == 204
        assert seen == [("ready", tenant.owner, "e.md"), ("deleted", tenant.owner, "e.md")]
    finally:
        jobs._ready_handlers.clear()
        jobs._deleted_handlers.clear()


async def test_the_job_routes_answer_through_the_toolbox(store, tenant, client):
    ws = await tenant.workspace("Routes")
    job_id = await addon.jobs.start(_ctx(store, tenant.owner), NAME, "slow", ws, {})
    res = await client.as_(tenant.owner).get(f"/api/v1/addon-jobs/{job_id}")
    assert res.status_code == 200 and res.json()["status"] == "waiting"
    res = await client.as_(tenant.owner).post(f"/api/v1/addon-jobs/{job_id}/stop")
    assert res.json()["status"] == "stopped"
    outsider = await tenant.member("nosy", scope="workspace", workspaces=[])
    assert (await client.as_(outsider).get(f"/api/v1/addon-jobs/{job_id}")).status_code == 404


# --- The worker's lane --------------------------------------------------------

async def test_the_worker_never_lets_addon_jobs_take_an_upload_slot(store, tenant, monkeypatch):
    from api.workers import worker

    ws = await tenant.workspace("Lane")
    addon_run = await store.agent_run_repo.enqueue_run(
        run_type=jobs.RUN_TYPE, agent_name="addon:jobtest", agent_version=None,
        payload={"addon": NAME, "job": "slow", "inputs": {}}, user_id=tenant.owner, workspace_id=ws,
        priority=-1001)
    ingest_run = await store.agent_run_repo.enqueue_run(
        run_type="test_lane_ingest", agent_name="test", agent_version=None, payload={},
        user_id=tenant.owner, workspace_id=ws, priority=-1000)
    # The lane is full: one add-on job is already running in this process.
    monkeypatch.setattr(worker, "claimed_addon_runs", {uuid.uuid4()})
    monkeypatch.setattr(worker, "inflight_by_user", {})
    try:
        claimed = await worker.fetch_pending_runs(limit=1)
        assert [str(run_id) for run_id, _ in claimed] == [str(ingest_run)]
        assert (await _run_row(store, addon_run))["status"] == "queued"
    finally:
        async with store.agent_run_repo.get_async_session() as session:
            await session.execute(text("DELETE FROM agent_runs WHERE id IN (:a, :b)"),
                                  {"a": addon_run, "b": ingest_run})
            await session.commit()
    assert worker.MAX_INFLIGHT >= worker.QUERY_CONCURRENCY + worker.INGEST_CONCURRENCY + worker.ADDON_CONCURRENCY


async def test_retry_rules():
    assert jobs._retryable(HTTPException(status_code=503))
    assert jobs._retryable(ConnectionError())
    assert not jobs._retryable(HTTPException(status_code=403))
    assert not jobs._retryable(HTTPException(status_code=404))
    assert not jobs._retryable(ValueError("a bug"))
    assert not jobs._retryable(asyncio.TimeoutError())
    assert json.dumps(jobs._PLAIN)  # every status has a plain word
