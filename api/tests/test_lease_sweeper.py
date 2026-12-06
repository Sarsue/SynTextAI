"""The sweeper must not take a run away from the process still executing it.

Measured 2026-12-05: the machine slept mid-ingest; on each brief wake the
sweeper ran before the lease renewals and requeued three runs this same
process was still working on. These
tests run against the real database because the bug lives in the SQL.
"""
import os
import uuid
from datetime import datetime, timedelta

import pytest

from api.models.orm_models import AgentRun
from api.workers import worker

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _session_cm():
    return worker.get_repository_manager().agent_run_repo.get_async_session()


async def _expired_run(worker_id: str) -> uuid.UUID:
    past = datetime.utcnow() - timedelta(minutes=5)
    run = AgentRun(
        id=uuid.uuid4(), run_type="test_lease", agent_name="test", status="running",
        payload={}, locked_by=worker_id, locked_at=past, started_at=past,
        lease_expires_at=past, attempts=0, max_attempts=3,
    )
    async with _session_cm() as s:
        s.add(run)
        await s.commit()
    return run.id


async def _get(run_id):
    async with _session_cm() as s:
        return await s.get(AgentRun, run_id)


async def _delete(*ids):
    from sqlalchemy import delete
    async with _session_cm() as s:
        await s.execute(delete(AgentRun).where(AgentRun.id.in_(ids)))
        await s.commit()


@pytest.fixture
def db():
    try:
        worker.get_repository_manager()
    except Exception as exc:
        pytest.skip(f"no database: {exc}")


async def test_a_run_this_process_is_executing_survives_an_expired_lease(db, monkeypatch):
    me = os.getenv("WORKER_ID") or str(os.getpid())
    mine = await _expired_run(me)
    dead = await _expired_run("some-dead-worker")
    monkeypatch.setattr(worker, "executing_runs", {mine})
    try:
        await worker.reclaim_expired_runs()

        kept = await _get(mine)
        assert kept.status == "running"
        assert kept.lease_expires_at.replace(tzinfo=None) > datetime.utcnow(), "the sweep should renew our own lease"

        requeued = await _get(dead)
        assert requeued.status == "queued", "a run nobody is executing is still reclaimed"
        assert requeued.attempts == 1
    finally:
        await _delete(mine, dead)
