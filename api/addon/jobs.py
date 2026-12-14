"""Long work for add-ons: background jobs on the worker, and events.

Approved by Osas, 2026-12-12 (step 3 of add-on contract v1). What runs a tool
(api/addon/tools.py, which declares each tool's job here): the app starts it, the
worker runs it, people watch it and can stop it. Add-ons declare tools, not jobs.

    @jobs.job("expense_presort", "sort", needs=addon.UPLOAD, time_limit=600)
    async def sort(job: addon.Job, inputs: dict):
        rows = ...
        for n, row in enumerate(rows, 1):
            await job.progress(n, len(rows), f"Sorting line {n} of {len(rows)}")
            ...
        await addon.results.save_file(job, job.workspace_id, filename="sorted.csv", data=out)

    job_id = await jobs.start(ctx, "expense_presort", "sort", workspace_id, {"file_id": 7})

Jobs ride the queue uploads and answers already use (agent_runs, run_type
"addon_job"), in their own lane (worker.py ADDON_CONCURRENCY), so they never
take a slot from an upload or an answer.

The guarantees, and where each is kept:
    one owner, one workspace   fixed in the run row at start; a Job carries both
    permission when it runs    run_job checks `needs` before the job starts; every
                               toolbox call inside checks again
    progress                   job.progress(), merged into the run's result and
                               pushed to the person live
    stop                       stop() marks it; the job ends at its next progress
                               or check, and what it saved is removed
    time limit                 asyncio.wait_for, 10 minutes default, 60 at most
    no second copy             everything a job saves through addon.results is
                               recorded on the run; each attempt removes the last
                               attempt's output before it starts
    retries only when useful   once, for a passing problem (the model or storage
                               was unavailable); never for a refusal or a bug
    failures say why           a plain message on the run; details in the log

Events (on_document_ready, on_document_deleted) run as the person who added or
deleted the document, with their permissions. They must be quick: real work
starts a tool.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy import text

from api.addon.context import DELETE, READ, UPLOAD, Context, Device, check_name
from api.core.permissions import Capability

logger = logging.getLogger(__name__)

RUN_TYPE = "addon_job"
DEFAULT_TIME_LIMIT = 600
MAX_TIME_LIMIT = 3600
MAX_INPUT_BYTES = 64 * 1024
MAX_WAITING_PER_PERSON = 5
PRIORITY = 300  # after uploads (200) and answers: people waiting on a page come first

# What people see, from the run's own status.
_PLAIN = {"queued": "waiting", "running": "running", "succeeded": "done",
          "failed": "failed", "cancelled": "stopped"}


class Stopped(Exception):
    """Raised inside a job when someone pressed stop."""


@dataclass
class JobSpec:
    addon: str
    name: str
    func: Callable[..., Awaitable[Any]]
    needs: Capability
    time_limit: int
    uses_model: bool = True


_jobs: Dict[str, JobSpec] = {}
_ready_handlers: List[tuple] = []
_deleted_handlers: List[tuple] = []


def job(addon: str, name: str, *, needs: Capability = UPLOAD, time_limit: int = DEFAULT_TIME_LIMIT,
        uses_model: bool = True):
    """Declare a job. `needs` is what the person must be allowed to do in the
    workspace, checked when it starts and again when it runs."""
    check_name(addon)
    check_name(name)
    if not 1 <= int(time_limit) <= MAX_TIME_LIMIT:
        raise ValueError(f"Job {addon}.{name}: time_limit must be 1 to {MAX_TIME_LIMIT} seconds")

    def register(func):
        _jobs[f"{addon}.{name}"] = JobSpec(addon, name, func, needs, int(time_limit), uses_model)
        return func
    return register


def on_document_ready(addon: str):
    """Declare a handler for "a document finished reading": (ctx, document)."""
    check_name(addon)

    def register(func):
        _ready_handlers.append((addon, func))
        return func
    return register


def on_document_deleted(addon: str):
    """Declare a handler for "a document was deleted": (ctx, document)."""
    check_name(addon)

    def register(func):
        _deleted_handlers.append((addon, func))
        return func
    return register


def declared() -> List[str]:
    return sorted(_jobs)


@dataclass
class Job(Context):
    """A Context for a running job: who started it, where, and how to report.

    job_id         the run's id
    workspace_id   the workspace it was started in, fixed
    device         the device it was started from, for shaping the result
    settings       the tool's settings when the run started (tools.settings_for)
    uses_model     False when the tool promised not to ask the AI model
    """
    job_id: str = ""
    workspace_id: int = 0
    settings: Dict[str, Any] = field(default_factory=dict)
    uses_model: bool = True
    _outputs: List[Dict[str, Any]] = field(default_factory=list, repr=False)

    async def progress(self, done: int, total: Optional[int] = None, message: str = "") -> None:
        """Say how far along the job is. Also where a stop takes effect."""
        await self.check_stopped()
        snapshot = {"done": int(done), "total": int(total) if total is not None else None,
                    "message": (message or "")[:200]}
        await _merge(self.store, self.job_id, {"progress": snapshot})
        await _tell(self.user_id, self.job_id, "running", snapshot)

    async def check_stopped(self) -> None:
        """Raise Stopped if someone pressed stop. Call it in long loops."""
        if (await _result(self.store, self.job_id)).get("stop"):
            raise Stopped()

    async def record_output(self, kind: str, output_id: int) -> None:
        """Called by addon.results, so a retry or stop can remove what this made."""
        self._outputs.append({"kind": kind, "id": int(output_id)})
        await _merge(self.store, self.job_id, {"outputs": self._outputs})

    async def record_text(self, text: Dict[str, Any]) -> None:
        """Called by addon.results.save_text: the text this run answers with.
        Kept on the run, so it lives and dies with it."""
        await _merge(self.store, self.job_id, {"text": text})


# --- Run rows ----------------------------------------------------------------

async def _merge(store, job_id: str, patch: Dict[str, Any]) -> None:
    # One atomic statement, so a stop written by the app and progress written by
    # the worker never overwrite each other.
    async with store.agent_run_repo.get_async_session() as session:
        await session.execute(
            text("UPDATE agent_runs SET result = COALESCE(result, '{}'::jsonb) || CAST(:p AS JSONB), "
                 "updated_at = now() WHERE id = :id"),
            {"p": json.dumps(patch), "id": str(job_id)})
        await session.commit()


async def _row(store, job_id: str) -> Optional[Dict[str, Any]]:
    try:
        uuid.UUID(str(job_id))
    except ValueError:
        return None
    async with store.agent_run_repo.get_async_session() as session:
        row = (await session.execute(
            text("SELECT id, status, payload, result, user_id, workspace_id, last_error, attempts, "
                 "created_at, finished_at FROM agent_runs WHERE id = :id AND run_type = :t"),
            {"id": str(job_id), "t": RUN_TYPE})).mappings().first()
    return dict(row) if row else None


async def _result(store, job_id: str) -> Dict[str, Any]:
    row = await _row(store, job_id)
    return (row or {}).get("result") or {}


async def _tell(user_id: int, job_id: str, state: str, progress: Optional[Dict[str, Any]] = None,
                error: Optional[str] = None) -> None:
    try:
        from api.core.events import notify_client
        await notify_client(user_id=int(user_id), event_type="addon_job",
                            data={"job_id": str(job_id), "status": _PLAIN.get(state, state),
                                  "progress": progress, "error": error})
    except Exception:
        logger.debug("Could not push add-on job %s update", job_id, exc_info=True)


# --- Starting, watching, stopping (the app side) -----------------------------

async def start(ctx: Context, addon: str, name: str, workspace_id: int, inputs: Dict[str, Any],
                *, settings: Optional[Dict[str, Any]] = None) -> str:
    """Queue a job for the worker and return its id."""
    spec = _jobs.get(f"{addon}.{name}")
    if spec is None:
        raise ValueError(f"No job {addon}.{name}; declare it with @addon.tool")
    await ctx.require(spec.needs, workspace_id)
    encoded = json.dumps(inputs or {})
    if len(encoded.encode("utf-8")) > MAX_INPUT_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Too much input for one job")
    async with ctx.store.agent_run_repo.get_async_session() as session:
        waiting = (await session.execute(
            text("SELECT count(*) FROM agent_runs WHERE run_type = :t AND user_id = :u "
                 "AND status IN ('queued', 'running')"),
            {"t": RUN_TYPE, "u": ctx.user_id})).scalar()
    if waiting >= MAX_WAITING_PER_PERSON:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="You already have several tools running. Wait for one to finish.")
    run_id = await ctx.store.agent_run_repo.enqueue_run(
        run_type=RUN_TYPE, agent_name=f"addon:{addon}", agent_version=None,
        payload={"addon": addon, "job": name, "inputs": json.loads(encoded),
                 # Fixed when the run starts, so a setting changed mid-run
                 # does not change a half-done job, and a retry runs the same.
                 "settings": settings or {},
                 "device": {"kind": ctx.device.kind, "installed": ctx.device.installed,
                            "width": ctx.device.width},
                 "language": ctx.language},
        user_id=ctx.user_id, workspace_id=int(workspace_id), priority=PRIORITY, max_attempts=2,
    )
    if not run_id:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Could not start the job")
    return str(run_id)


def _public(row: Dict[str, Any], viewer: Optional[int] = None) -> Dict[str, Any]:
    result = row.get("result") or {}
    answer = result.get("text") if row["status"] == "succeeded" else None
    if answer and answer.get("private") and row["user_id"] != viewer:
        answer = None
    payload = row.get("payload") or {}
    return {
        "id": str(row["id"]),
        "addon": payload.get("addon"),
        "job": payload.get("job"),
        "workspace_id": row["workspace_id"],
        "status": _PLAIN.get(row["status"], row["status"]),
        "stopping": bool(result.get("stop")) and row["status"] in ("queued", "running"),
        "progress": result.get("progress"),
        "outputs": result.get("outputs", []) if row["status"] == "succeeded" else [],
        # Text with its sources, for a tool that produces text (Chat, Summarize).
        "text": answer,
        "error": result.get("error") if row["status"] == "failed" else None,
        "started_by": row["user_id"],
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "finished_at": row["finished_at"].isoformat() if row.get("finished_at") else None,
    }


async def _visible(ctx: Context, job_id: str) -> Dict[str, Any]:
    row = await _row(ctx.store, job_id)
    # Not found for anyone who cannot read the workspace, so job ids elsewhere
    # stay unknown.
    if not row or row["workspace_id"] is None or not await ctx.can(READ, row["workspace_id"]):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such job")
    return row


async def get(ctx: Context, job_id: str) -> Dict[str, Any]:
    """A job's status, progress, and what it made. Anyone who may read its workspace."""
    return _public(await _visible(ctx, job_id), ctx.user_id)


async def stop(ctx: Context, job_id: str) -> Dict[str, Any]:
    """Stop a job: whoever started it, or someone who may delete documents there."""
    row = await _visible(ctx, job_id)
    if row["user_id"] != ctx.user_id and not await ctx.can(DELETE, row["workspace_id"]):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Only the person who started this, or an admin, can stop it.")
    if row["status"] in ("succeeded", "failed", "cancelled"):
        return _public(row)
    await _merge(ctx.store, job_id, {"stop": True})
    async with ctx.store.agent_run_repo.get_async_session() as session:
        # A job still waiting never starts.
        await session.execute(
            text("UPDATE agent_runs SET status = 'cancelled', finished_at = now(), updated_at = now() "
                 "WHERE id = :id AND status = 'queued'"), {"id": str(job_id)})
        await session.commit()
    return _public(await _row(ctx.store, job_id))


# --- Running (the worker side) -----------------------------------------------

def _retryable(exc: BaseException) -> bool:
    """A passing problem worth one more try: something we depend on was down."""
    if isinstance(exc, HTTPException):
        return exc.status_code in (502, 503, 504)
    return isinstance(exc, (ConnectionError, OSError)) and not isinstance(exc, (FileNotFoundError, PermissionError))


def _plain_error(exc: BaseException) -> str:
    if isinstance(exc, HTTPException) and isinstance(exc.detail, str):
        return exc.detail
    if isinstance(exc, asyncio.TimeoutError):
        return "It took too long and was stopped."
    return "Something went wrong in this tool. The details are in the server log."


async def _remove_outputs(store, outputs: List[Dict[str, Any]]) -> None:
    from api.core.utils import delete_document
    for output in outputs or []:
        try:
            if output.get("kind") == "draft":
                await store.draft_repo.delete(int(output["id"]))
            elif output.get("kind") == "file":
                record = await store.file_repo.get_file_by_id(int(output["id"]))
                if record:
                    if record.get("file_url"):
                        await asyncio.to_thread(delete_document, record["file_url"])
                    await store.file_repo.delete_file_entry(int(output["id"]))
        except Exception:
            logger.exception("Could not remove add-on job output %s", output)


async def _finish(store, job_id: str, state: str, *, error: Optional[str] = None,
                  requeue: bool = False) -> None:
    async with store.agent_run_repo.get_async_session() as session:
        if requeue:
            await session.execute(
                text("UPDATE agent_runs SET status = 'queued', attempts = attempts + 1, "
                     "run_after = now() + interval '30 seconds', locked_by = NULL, locked_at = NULL, "
                     "lease_expires_at = NULL, last_error = :e, updated_at = now() WHERE id = :id"),
                {"id": str(job_id), "e": error})
        else:
            await session.execute(
                text("UPDATE agent_runs SET status = :s, finished_at = now(), last_error = :e, "
                     "lease_expires_at = NULL, updated_at = now() WHERE id = :id"),
                {"id": str(job_id), "s": state, "e": error})
        await session.commit()


async def run_job(store, job_id: str) -> str:
    """Run one queued add-on job to the end. Returns the final status.

    Called by the worker inside the add-on lane. Never raises: every ending is
    written to the run, because an exception here would only reach a log.
    """
    row = await _row(store, job_id)
    if not row:
        return "missing"
    payload = row["payload"] or {}
    result = row.get("result") or {}
    user_id, workspace_id = row["user_id"], row["workspace_id"]
    spec = _jobs.get(f"{payload.get('addon')}.{payload.get('job')}")

    # Whatever an earlier attempt saved goes first, so this attempt's output is
    # the only copy, whether the last one crashed, timed out or was reclaimed.
    await _remove_outputs(store, result.get("outputs"))
    await _merge(store, job_id, {"outputs": [], "progress": None, "text": None})

    if result.get("stop"):
        await _finish(store, job_id, "cancelled")
        await _tell(user_id, job_id, "cancelled")
        return "cancelled"
    if spec is None or user_id is None or workspace_id is None:
        error = "That tool is not installed on this server any more."
        await _merge(store, job_id, {"error": error})
        await _finish(store, job_id, "failed", error=error)
        await _tell(user_id, job_id, "failed", error=error)
        return "failed"

    device = payload.get("device") or {}
    ctx = Job(user_id=int(user_id), language=payload.get("language"),
              device=Device(kind=device.get("kind", "unknown"), installed=bool(device.get("installed")),
                            width=device.get("width")),
              store=store, job_id=str(job_id), workspace_id=int(workspace_id),
              settings=dict(payload.get("settings") or {}), uses_model=spec.uses_model)
    try:
        await ctx.require(spec.needs, workspace_id)
        await _tell(user_id, job_id, "running")
        await asyncio.wait_for(spec.func(ctx, payload.get("inputs") or {}), timeout=spec.time_limit)
    except Stopped:
        await _remove_outputs(store, ctx._outputs)
        await _merge(store, job_id, {"outputs": []})
        await _finish(store, job_id, "cancelled")
        await _tell(user_id, job_id, "cancelled")
        return "cancelled"
    except Exception as exc:
        await _remove_outputs(store, ctx._outputs)
        await _merge(store, job_id, {"outputs": []})
        attempts = int(row.get("attempts") or 0) + 1
        error = _plain_error(exc)
        if _retryable(exc) and attempts < 2:
            logger.warning("Add-on job %s (%s.%s) will retry: %r", job_id, spec.addon, spec.name, exc)
            await _finish(store, job_id, "queued", error=error, requeue=True)
            return "queued"
        if isinstance(exc, HTTPException) and exc.status_code < 500:
            logger.info("Add-on job %s (%s.%s) refused: %s", job_id, spec.addon, spec.name, error)
        else:
            logger.exception("Add-on job %s (%s.%s) failed", job_id, spec.addon, spec.name)
        await _merge(store, job_id, {"error": error})
        await _finish(store, job_id, "failed", error=error)
        await _tell(user_id, job_id, "failed", error=error)
        return "failed"
    await _finish(store, job_id, "succeeded")
    await _tell(user_id, job_id, "succeeded")
    return "succeeded"


# --- Events -------------------------------------------------------------------

async def _fire(handlers: List[tuple], store, user_id: Optional[int], document: Dict[str, Any], what: str) -> None:
    if not handlers or user_id is None:
        return
    ctx = Context(user_id=int(user_id), language=None, device=Device(), store=store)
    for addon, func in handlers:
        try:
            await asyncio.wait_for(func(ctx, dict(document)), timeout=30)
        except Exception:
            logger.exception("Add-on %s: %s handler failed", addon, what)


async def document_ready(store, *, user_id: Optional[int], file_id: int) -> None:
    """Tell add-ons a document finished reading. Run by the worker after an ingest."""
    if not _ready_handlers:
        return
    record = await store.file_repo.get_file_by_id(int(file_id))
    if record and record.get("workspace_id") is not None:
        await _fire(_ready_handlers, store, user_id, {
            "id": record["id"], "name": record["file_name"], "workspace_id": record["workspace_id"],
            "type": record.get("file_type"),
        }, "document ready")


async def document_deleted(store, *, user_id: Optional[int], record: Dict[str, Any]) -> None:
    """Tell add-ons a document was deleted. Run by the app after the delete."""
    if record and record.get("workspace_id") is not None:
        await _fire(_deleted_handlers, store, user_id, {
            "id": record["id"], "name": record["file_name"], "workspace_id": record["workspace_id"],
            "type": record.get("file_type"),
        }, "document deleted")


__all__ = ["Job", "Stopped", "declared", "document_deleted", "document_ready", "get", "job",
           "on_document_deleted", "on_document_ready", "run_job", "start", "stop"]
