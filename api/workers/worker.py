#!/usr/bin/env python
"""
SynText AI File Processing Worker

This standalone worker script processes files asynchronously by:
1. Querying the database for files with 'uploaded' status
2. Processing files in parallel with controlled concurrency
3. Updating file statuses to track progress

Run this worker in a separate process from the API server
for scalable background processing.
"""

import asyncio
import json
import logging
import os
import sys
import signal
import time
from contextlib import asynccontextmanager
from sqlalchemy import text
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse
import uuid
from dotenv import load_dotenv
from pathlib import Path
from api.core.events import (
    WORK_CHANNEL,
    aclose as aclose_events,
    announce_client_event,
    is_enabled as is_events_enabled,
    listen,
    # One copy, shared with update_file_status. The worker's own version and
    # the repository's had drifted: only this one sent the shared secret, so
    # every file status change was refused by the API in silence.
    notify_client,
)
from api.core.timing import emit
from api.models.orm_models import AgentRun
from api.workflows.tasks import process_file_data
# Add the parent directory to sys.path to fix imports
base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, base_dir)

# Load environment variables from .env file in the project root
env_path = os.path.join(base_dir, '.env')
if os.path.exists(env_path):
    load_dotenv(dotenv_path=env_path)
    print(f"Loaded environment variables from {env_path}")
else:
    print(f"Warning: .env file not found at {env_path}")
    # Try to load from default location as fallback
    load_dotenv()

# Verify required database configuration
required_db_vars = [
    'DATABASE_NAME',
    'DATABASE_USER',
    'DATABASE_PASSWORD',
    'DATABASE_HOST',
    'DATABASE_PORT'
]

missing_vars = [var for var in required_db_vars if not os.getenv(var)]
if missing_vars:
    raise EnvironmentError(
        f"Missing required database configuration: {', '.join(missing_vars)}"
    )

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
from api.core import install
from api.core import addons
from api.addon import jobs as addon_jobs
import api.builtin  # noqa: F401  Syntext's own tools (Write) run here as jobs
from api.addon.jobs import RUN_TYPE as ADDON_RUN_TYPE
from api.services import llm_service
logger = logging.getLogger('syntextai-worker')

# --------------------------------------------------------------------------
# Concurrency
#
# Ingestion and querying have completely different cost profiles, so they get
# separate budgets. A single global limit meant a chat question queued behind a
# document upload: with the old MAX_CONCURRENT_TASKS=1, one tenant uploading a
# 500-page PDF blocked every other tenant from getting an answer at all.
#
#   queries  are IO-bound: retrieval plus HTTP calls to the embedding and chat
#            endpoints. No local model is loaded (the "cross-encoder" reranker
#            is embedding-similarity based), so these are cheap and several run
#            at once.
#   ingests  are the memory-hungry side, so they stay tightly capped, and a
#            file at or above HEAVY_FILE_BYTES additionally takes an exclusive
#            slot so two big documents never overlap.
#
# Memory: Docling reads a whole document in one conversion and holds its
# models (layout, tables, figure descriptions) in the process, so an ingest is
# the memory-heavy job. Storing is still batched 50 pages at a time.
#
# The worker container is capped at 2GB. Watch actual RSS against the TIMING
# logs before raising INGEST_CONCURRENCY further.
# --------------------------------------------------------------------------
QUERY_CONCURRENCY = int(os.getenv("QUERY_CONCURRENCY", "4"))
INGEST_CONCURRENCY = int(os.getenv("INGEST_CONCURRENCY", "2"))

# A file at or above this size takes the exclusive heavy slot.
HEAVY_FILE_BYTES = int(os.getenv("HEAVY_FILE_BYTES", str(8 * 1024 * 1024)))

# How many jobs one person may have running in each lane, so nobody queueing
# twenty of something starves everyone else. Per lane, not in all: counted
# together, a person with three uploads waiting could not get a question
# answered until one finished (found 2026-12-23).
MAX_RUNS_PER_USER = int(os.getenv("MAX_RUNS_PER_USER", "3"))

# Add-on jobs (api/addon/jobs.py) get their own lane, one at a time by default,
# and their own room in MAX_INFLIGHT, so they never take a slot from an upload
# or an answer. The fetch below also refuses to claim one while the lane is
# full: a claimed job waiting on the semaphore would still hold an in-flight
# slot. Heavy work (video) does not belong in this process at all; it shares
# memory with document reading (overview, Add-ons).
ADDON_CONCURRENCY = int(os.getenv("ADDON_CONCURRENCY", "1"))

# Total in-flight ceiling across all run types.
MAX_INFLIGHT = int(os.getenv(
    "MAX_INFLIGHT", str(QUERY_CONCURRENCY + INGEST_CONCURRENCY + ADDON_CONCURRENCY)))

# Idle poll interval. The loop also wakes as soon as any running task finishes,
# so this only governs how long it sleeps when there is nothing to do.
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "30"))

# Runs whose lease expired are considered abandoned (worker killed mid-job) and
# are returned to the queue.
LEASE_MINUTES = int(os.getenv("LEASE_MINUTES", "15"))

# A running job pushes its own lease forward this often. Without it the lease
# means "this job started less than LEASE_MINUTES ago", not "a worker is alive
# and holding it", so anything slower than the lease gets reclaimed while it is
# still working. Measured 2026-08-12: vision extraction on the 69-page Carrier
# manual takes about an hour, so the sweeper requeued it at 15, 30 and 45
# minutes and then marked it "worker presumed dead. Out of attempts." The worker
# was alive the whole time, and each requeue started a SECOND live extraction of
# the same document against a metered vision endpoint. Renewing at a third of
# the lease leaves two missed renewals of slack before a genuinely dead worker
# is reclaimed.
LEASE_RENEW_SECONDS = max(30, (LEASE_MINUTES * 60) // 3)

# API base URL for internal notifications (docker-compose sets this to http://syntextaiapp:3000)
API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:3000").rstrip("/")

# Proves to /internal/notify-client that a notification came from the worker.
# Only used on the fallback path, when a Redis publish did not go out. The
# endpoint refuses without it, so an unset value here means notifications are
# lost during a Redis outage rather than being accepted from anybody.


query_semaphore = asyncio.Semaphore(QUERY_CONCURRENCY)
ingest_semaphore = asyncio.Semaphore(INGEST_CONCURRENCY)
heavy_ingest_semaphore = asyncio.Semaphore(1)
addon_semaphore = asyncio.Semaphore(ADDON_CONCURRENCY)

# Each kind of work has its own lane, and a lane never claims more than it can
# run. A claimed run that only waits for a slot still holds one: the self-host
# setup reads one document at a time, and used to claim three.
LANES = {
    "query": QUERY_CONCURRENCY,
    "ingest": INGEST_CONCURRENCY,
    "addon": ADDON_CONCURRENCY,
}


def _lane(run_type: str) -> str:
    return {"ingest_file": "ingest", ADDON_RUN_TYPE: "addon"}.get(run_type, "query")


# Runs this process has claimed and not finished: run id -> (lane, user id).
claimed_runs: Dict[uuid.UUID, Tuple[str, Optional[int]]] = {}

# (lane, user id) -> when that person last got a turn, so people with documents
# waiting take turns instead of one person's twenty going first.
last_turn: Dict[Tuple[str, Optional[int]], float] = {}

# How long to wait before reading a document again when the AI service was down.
# After the last one the document fails, and a person can press Retry.
OUTAGE_DELAYS = (60, 300, 900, 3600)

# Runs this process is executing right now. The sweeper must never reclaim one
# of these, because this process is plainly alive and still working on it.
#
# Measured 2026-12-05: the dev Mac went to sleep mid-ingest and woke for 45
# seconds at a time (pmset log). Each time it woke, the sweeper's timer was
# overdue and ran before the lease renewals did, found the leases expired
# (wall-clock time had moved on while the process was frozen), and requeued
# three runs this same process was still executing. Any pause does this: a
# sleeping laptop server, a suspended VM, a stopped container. Renewal cannot
# win that race from inside the paused process, but the sweeper can know which
# runs are its own.
executing_runs: set = set()

# Track running tasks to ensure graceful shutdown. A set, because the loop adds
# and removes entries as jobs start and finish rather than in batches.
running_tasks: set = set()
shutdown_event = asyncio.Event()

# Set by the Redis listener when the API announces a queued run, so the loop
# stops waiting and goes to look. Cleared by the loop before each fetch.
work_available = asyncio.Event()

# How often to sweep for runs whose lease expired.
RECLAIM_INTERVAL = int(os.getenv("RECLAIM_INTERVAL", "60"))

# A sweep that comes round this much later than RECLAIM_INTERVAL means the loop
# itself was frozen; say so, since everything else on the loop was late too.
LOOP_STALL_SECONDS = RECLAIM_INTERVAL + max(POLL_INTERVAL, 60) + 60

# Liveness heartbeat. The worker serves no HTTP, so the image's HEALTHCHECK
# (which curls port 3000) could never pass for it and left the container
# permanently unhealthy, hiding real stalls. The loop touches this file on every
# iteration and the container healthcheck asserts it is recent.
HEARTBEAT_PATH = os.getenv("WORKER_HEARTBEAT_PATH", "/tmp/worker_heartbeat")


def _touch_heartbeat() -> None:
    try:
        Path(HEARTBEAT_PATH).write_text(str(int(time.time())))
    except Exception:
        logger.debug("Could not write heartbeat", exc_info=True)


# Global store instance to reuse across worker operations
_store = None



def get_repository_manager():
    """Get or create a RepositoryManager instance with proper database configuration"""
    global _store
    if _store is None:
        from api.models.async_db import get_database_url
        from api.repositories.repository_manager import RepositoryManager

        # Use centralized async database URL
        database_url = get_database_url()
        _store = RepositoryManager(database_url=database_url)
        logger.info("Created new RepositoryManager instance for worker")
        from api import privacy

        privacy.use_store(_store)  # the privacy filter reads its settings here
    else:
        logger.debug("Reusing existing RepositoryManager instance")

    return _store

async def update_file_status(file_id: int, status: str, error: str = None) -> None:
    """Update file status in the database using async SQLAlchemy ORM"""
    try:
        from sqlalchemy.exc import SQLAlchemyError
        from api.models.orm_models import File

        store = get_repository_manager()

        async with store.file_repo.get_async_session() as session:
            try:
                file = await session.get(File, file_id)

                if not file:
                    logger.error(f"File with ID {file_id} not found")
                    return

                file.processing_status = status
                if error:
                    # Note: File model doesn't have error_message field
                    # Error details are logged but not stored in database
                    logger.warning(f"File {file_id} error: {error}")

                await session.commit()
                logger.info(f"Successfully updated file {file_id} status to {status}")

                try:
                    user_id = getattr(file, 'user_id', None)
                    if user_id:
                        await notify_client(
                            user_id=int(user_id),
                            event_type="file_status_update",
                            data={"file_id": int(file_id), "status": status},
                        )
                except Exception as notify_err:
                    logger.debug(f"Failed to notify client for file {file_id} status {status}: {notify_err}")

            except SQLAlchemyError as e:
                await session.rollback()
                logger.error(f"Database error updating file {file_id} status: {str(e)}")
                raise

    except Exception as e:
        logger.exception(f"Error updating file {file_id} status: {str(e)}")
        raise


async def update_agent_run(
    run_id: uuid.UUID,
    *,
    status: str,
    result: Optional[Dict[str, Any]] = None,
    last_error: Optional[str] = None,
    started_at: Optional[datetime] = None,
    finished_at: Optional[datetime] = None,
    locked_by: Optional[str] = None,
    locked_at: Optional[datetime] = None,
    lease_expires_at: Optional[datetime] = None,
) -> None:
    store = get_repository_manager()
    async with store.agent_run_repo.get_async_session() as session:
        run = await session.get(AgentRun, run_id)
        if not run:
            return
        run.status = status
        if result is not None:
            run.result = result
        if last_error is not None:
            run.last_error = last_error
        if started_at is not None:
            run.started_at = started_at
        if finished_at is not None:
            run.finished_at = finished_at
        if locked_by is not None:
            run.locked_by = locked_by
        if locked_at is not None:
            run.locked_at = locked_at
        if lease_expires_at is not None:
            run.lease_expires_at = lease_expires_at
        run.updated_at = datetime.utcnow()
        await session.commit()


@asynccontextmanager
async def _acquire_slot(run_type: str, payload: Dict[str, Any]):
    """Take the right concurrency slot for this run type.

    Queries and ingests draw on separate budgets so neither can starve the
    other, and a large file additionally takes the exclusive heavy slot.
    """
    if run_type == "answer_query":
        async with query_semaphore:
            yield
        return

    if run_type == ADDON_RUN_TYPE:
        async with addon_semaphore:
            yield
        return

    file_bytes = payload.get("file_size_bytes") or 0
    is_heavy = file_bytes >= HEAVY_FILE_BYTES

    async with ingest_semaphore:
        if is_heavy:
            async with heavy_ingest_semaphore:
                logger.info(
                    f"Ingest holding exclusive heavy slot ({file_bytes} bytes >= {HEAVY_FILE_BYTES})"
                )
                yield
        else:
            yield


from api.agents.progress import ProgressPublisher
from api.agents.trace import public_trace


def _live_trace(result: Dict[str, Any], started_at: Optional[datetime]) -> Optional[Dict[str, Any]]:
    """The reader's summary of how this answer was made, or None.

    Never raises. It is a line under an answer that has already been saved,
    and the first version failed the whole answer on a timestamp: started_at
    comes back from Postgres timezone-aware and datetime.utcnow() is naive, so
    the subtraction raised and the reader got "can't subtract offset-naive and
    offset-aware datetimes" in place of their answer (driven 2026-09-23).
    """
    try:
        # Names come from the chunks the answer was built from, which are
        # this workspace's documents by construction.
        names = {
            c.get("file_id"): c.get("file_name")
            for c in (result.get("context_chunks") or [])
            if isinstance(c, dict) and c.get("file_id")
        }
        seconds = None
        if started_at is not None:
            now = datetime.now(started_at.tzinfo) if started_at.tzinfo else datetime.utcnow()
            seconds = (now - started_at).total_seconds()
        return public_trace(_run_record(result), seconds, names)
    except Exception as e:
        logger.warning(f"Could not build the answer trace: {e}")
        return None


def _run_record(result: Dict[str, Any]) -> Dict[str, Any]:
    """What is worth keeping about a query run.

    Not the whole result. context_chunks carries the full text of every
    retrieved page, so storing the result verbatim wrote something like fifty
    kilobytes of duplicated document text into agent_runs.result for every
    question asked, none of which anything ever read back.

    What is worth keeping is the trace: which queries the model issued, what
    came back, and how much of it was new. That is the difference between "the
    query was bad", "retrieval was fine and the answer ignored it", "it stopped
    too early" and "it asked the same thing three times", which are four
    different fixes that look identical from the answer alone.
    """
    # Runs recorded before the multi-agent graph also carry
    # "information_needs", "covered_needs" and "retrievals", from the search
    # loop the coordinator replaced. Nothing writes them any more.
    keep = {
        k: result.get(k)
        for k in ("mode", "error",
                  # How the coordinator decided (answer, delegate, gathered,
                  # nothing, deadline, error), and per document worker
                  # whether that document answered.
                  "plan", "workers",
                  # Every query the models chose, in order. Runs before
                  # 2026-09-28 carry rewritten_query and expanded_terms
                  # instead, from the fixed pipeline this replaced.
                  "searches",
                  # What the provider charged for this question, per model.
                  "cost",
                  # What the verifier found: how many cited claims held up,
                  # how many had their citation moved, how many it flagged.
                  "verification")
        if result.get(k) is not None
    }
    chunks = result.get("context_chunks") or []
    keep["context_chunks"] = len(chunks)
    # Which documents actually answered, as ids rather than text. The count
    # above says how much context there was; this says where it came from, and
    # it is the only way to answer "which of my documents has never once been
    # used", which is usually a document that failed to extract properly.
    # Cheap: a handful of integers against a count that was already stored.
    keep["cited_file_ids"] = sorted(
        {c.get("file_id") for c in chunks if isinstance(c, dict) and c.get("file_id")}
    )
    # Which pages, in the order the answer was given them, as "file:page".
    # Without it "the coordinator chose the wrong passage" and "the writer
    # misread the right one" look the same in the record (2026-10-15, HVAC
    # Q3: an answer from page 55 when the code table is on page 33).
    keep["pages"] = [
        f"{c.get('file_id')}:{c.get('page_number')}"
        for c in chunks if isinstance(c, dict) and c.get("file_id")
    ]
    return keep


async def process_agent_run(run_id: uuid.UUID) -> None:
    store = get_repository_manager()

    async with store.agent_run_repo.get_async_session() as session:
        run = await session.get(AgentRun, run_id)
        if not run:
            return
        payload = run.payload or {}
        run_type = run.run_type
        run_user_id = run.user_id
        queued_at = run.created_at
        started_at = run.started_at

    # Queue wait is the headline latency number: how long the user sat there
    # after uploading or asking before any work began.
    if queued_at and started_at:
        emit(
            "queue_wait",
            ms=(started_at - queued_at).total_seconds() * 1000,
            run_type=run_type,
            user_id=run_user_id,
        )

    async with _acquire_slot(run_type, payload):
        if shutdown_event.is_set():
            return

        if run_type == ADDON_RUN_TYPE:
            # run_job writes every ending to the run itself, including a retry.
            await addon_jobs.run_job(store, str(run_id))
            return

        if run_type == "ingest_file":
            file_id = payload.get("file_id")
            user_id = payload.get("user_id")
            filename = payload.get("filename")
            file_url = payload.get("file_url")
            workspace_id = payload.get("workspace_id")
            comprehension_level = payload.get("comprehension_level") or "Beginner"

            if not file_id or not user_id or not filename or not file_url:
                await update_agent_run(
                    run_id,
                    status="failed",
                    last_error="Missing required payload fields for ingest_file",
                    finished_at=datetime.utcnow(),
                )
                return


            try:
                # A YouTube link (api/ingestion/links.py): its audio is fetched
                # into storage here, once, then read like an uploaded file. A
                # retry after a crash finds it stored and goes straight on.
                source_url = payload.get("source_url")
                if source_url:
                    from api.core.storage_backends import get_backend
                    from api.core.utils import object_path_from_url
                    from api.ingestion.links import fetch_youtube_audio

                    object_path = object_path_from_url(str(file_url))
                    if not await asyncio.to_thread(get_backend().exists, object_path):
                        await update_file_status(int(file_id), "extracting")
                        size = await asyncio.to_thread(fetch_youtube_audio, str(source_url), object_path)
                        logger.info(f"Fetched {filename} from {source_url}: {size} bytes")

                result = await process_file_data(
                    file_id=int(file_id),
                    user_id=int(user_id),
                    filename=str(filename),
                    file_url=str(file_url),
                    workspace_id=int(workspace_id) if workspace_id is not None else None,
                    comprehension_level=str(comprehension_level),
                )

                final_status = result.get(
                    "final_status",
                    "processed" if result.get("success", False) else "failed",
                )
                await update_file_status(int(file_id), final_status)

                await update_agent_run(
                    run_id,
                    status="succeeded" if result.get("success", False) else "failed",
                    result=result,
                    finished_at=datetime.utcnow(),
                )
                return
            except llm_service.ProviderUnavailable as e:
                if await _wait_for_provider(run_id, str(e)):
                    # "uploaded" is what the app shows as waiting its turn.
                    await update_file_status(int(file_id), "uploaded")
                    return
                await update_file_status(int(file_id), "failed", error=str(e))
                await update_agent_run(run_id, status="failed", last_error=str(e)[:2000],
                                       finished_at=datetime.utcnow())
                return
            except Exception as e:
                from api.ingestion.links import LinkRefused
                if isinstance(e, LinkRefused):              # its message is for the person: the file list shows it
                    await update_file_status(int(file_id), "failed", error=str(e))
                    await update_agent_run(run_id, status="failed", last_error=str(e)[:2000], result={"plain": str(e)},
                                           finished_at=datetime.utcnow())
                    return
                try:
                    await update_file_status(int(file_id), "failed", error=str(e))
                except Exception:
                    pass

                await update_agent_run(
                    run_id,
                    status="failed",
                    last_error=str(e)[:2000],
                    finished_at=datetime.utcnow(),
                )
                raise

        if run_type == "answer_query":
            from api.workflows.tasks import run_query_pipeline

            user_id = payload.get("user_id")
            history_id = payload.get("history_id")
            message = payload.get("message")
            # None means "answer in the language of the question".
            language = payload.get("language") or None
            comprehension_level = payload.get("comprehension_level") or "beginner"
            workspace_id = payload.get("workspace_id")
            file_id = payload.get("file_id")

            if not user_id or not history_id or not message:
                await update_agent_run(
                    run_id,
                    status="failed",
                    last_error="Missing required payload fields for answer_query",
                    finished_at=datetime.utcnow(),
                )
                return

            try:
                accessible_ids = None
                if not workspace_id:
                    accessible_ids = await store.workspace_repo.accessible_workspace_ids(int(user_id))
                formatted_history = await store.chat_repo.format_user_chat_history(
                    int(history_id), int(user_id), accessible_workspace_ids=accessible_ids
                )
                # Each step and the answer's text, to the asker's browser as
                # they happen. Closed before the final answer is sent, so the
                # finished message is always the last thing the browser hears.
                progress = ProgressPublisher(
                    lambda payload: notify_client(
                        user_id=int(user_id), event_type="answer_progress", data=payload
                    ),
                    history_id=int(history_id),
                ).start()
                try:
                    result = await run_query_pipeline(
                        user_id=int(user_id),
                        message=str(message),
                        language=language,
                        comprehension_level=str(comprehension_level),
                        formatted_history=formatted_history,
                        workspace_id=int(workspace_id) if workspace_id is not None else None,
                        file_id=int(file_id) if file_id is not None else None,
                        progress=progress,
                    )
                finally:
                    await progress.close()
                response = result.get("response")
                if response:
                    answer_message_id = await store.chat_repo.add_message(
                        content=str(response),
                        sender="bot",
                        user_id=int(user_id),
                        chat_history_id=int(history_id),
                    )
                    # Tie this run to the answer it produced, so a thumbs-down
                    # on that message can be read next to what was retrieved,
                    # whether coverage was satisfied, and how much context the
                    # model was given. Without it a rating can only be matched
                    # to a run by timestamp within a conversation, which is a
                    # guess. Never raises: the answer is already saved and the
                    # customer is waiting, so a missing link must not fail it.
                    if answer_message_id:
                        await store.chat_repo.link_run_to_message(
                            run_id, int(answer_message_id)
                        )
                    # What the reader may see of how this answer was made,
                    # the same summary a reload builds from the stored run.
                    # Names come from the chunks the answer was built from,
                    # which are this workspace's documents by construction.
                    trace = _live_trace(result, started_at)
                    await notify_client(
                        user_id=int(user_id),
                        event_type="message_received",
                        data={
                            "status": "success",
                            "history_id": int(history_id),
                            "message": str(response),
                            # The saved id, so the answer can be rated at once
                            # rather than only after a reload replaces the
                            # placeholder id the browser gave it.
                            "message_id": int(answer_message_id) if answer_message_id else None,
                            "trace": trace,
                        },
                    )

                await update_agent_run(
                    run_id,
                    status="succeeded",
                    result=_run_record(result),
                    finished_at=datetime.utcnow(),
                )
                return
            except Exception as e:
                await notify_client(
                    user_id=int(user_id),
                    event_type="message_received",
                    data={"status": "error", "error": str(e)},
                )
                await update_agent_run(
                    run_id,
                    status="failed",
                    last_error=str(e)[:2000],
                    finished_at=datetime.utcnow(),
                )
                raise

        await update_agent_run(
            run_id,
            status="failed",
            last_error=f"Unsupported run_type: {run_type}",
            finished_at=datetime.utcnow(),
        )
        return


async def _wait_for_provider(run_id: uuid.UUID, reason: str) -> bool:
    """Put a run back in the queue for later. False when it has waited enough.

    Counted in the payload, apart from `attempts`, which counts dead workers:
    an outage must not use up the chances a crash gets.
    """
    store = get_repository_manager()
    async with store.agent_run_repo.get_async_session() as session:
        run = await session.get(AgentRun, run_id)
        waits = int((run.payload or {}).get("outage_waits", 0)) if run else len(OUTAGE_DELAYS)
        if waits >= len(OUTAGE_DELAYS):
            return False
        run.payload = {**run.payload, "outage_waits": waits + 1}
        run.status = "queued"
        run.run_after = datetime.utcnow() + timedelta(seconds=OUTAGE_DELAYS[waits])
        run.locked_by = run.locked_at = run.lease_expires_at = None
        run.last_error = reason[:2000]
        run.updated_at = datetime.utcnow()
        await session.commit()
    logger.warning("Run %s waits %ss for the AI service: %s", run_id, OUTAGE_DELAYS[waits], reason)
    return True


async def renew_lease(run_id: uuid.UUID) -> bool:
    """Push one running run's lease forward. False means we no longer hold it.

    Deliberately conditional on the row still being ours and still running: if
    the sweeper already reclaimed this run, renewing would drag a row somebody
    else now owns, and two workers would believe they hold the same job.
    """
    try:
        from sqlalchemy import update as sa_update

        store = get_repository_manager()
        worker_id = os.getenv("WORKER_ID") or str(os.getpid())
        now = datetime.utcnow()
        async with store.agent_run_repo.get_async_session() as session:
            res = await session.execute(
                sa_update(AgentRun)
                .where(
                    AgentRun.id == run_id,
                    AgentRun.status == "running",
                    AgentRun.locked_by == str(worker_id),
                )
                .values(lease_expires_at=now + timedelta(minutes=LEASE_MINUTES), updated_at=now)
            )
            await session.commit()
            return res.rowcount > 0
    except Exception as e:
        logger.warning(f"Could not renew lease for run {run_id}: {e}")
        # Not fatal on its own. A single failed renewal still leaves most of the
        # lease in hand, and the next tick will try again.
        return True


async def _hold_lease(run_id: uuid.UUID) -> None:
    """Renew a run's lease for as long as its job is running."""
    while True:
        await asyncio.sleep(LEASE_RENEW_SECONDS)
        still_ours = await renew_lease(run_id)
        if not still_ours:
            # The job is still executing here, so this is the moment the run got
            # taken away from us. Say so loudly: the alternative is two workers
            # doing the same paid work and neither of them mentioning it.
            logger.error(
                f"Run {run_id} was reclaimed while this worker is still executing it. "
                "Lease renewal is losing to the sweeper."
            )
            emit("lease_lost_while_running", run_id=str(run_id))
            return


async def reclaim_expired_runs() -> int:
    """Return abandoned runs to the queue.

    `lease_expires_at` was previously written but never read, so a worker killed
    mid-job left its runs stuck in "running" forever: never retried, never
    surfaced, invisible to the user whose upload silently stopped.
    """
    try:
        from sqlalchemy import select

        # Ours first: push their leases forward so another worker's sweeper
        # does not take them either, then leave them out of this sweep.
        mine = list(executing_runs)
        for run_id in mine:
            await renew_lease(run_id)

        store = get_repository_manager()
        async with store.agent_run_repo.get_async_session() as session:
            now = datetime.utcnow()
            conditions = [
                AgentRun.status == "running",
                AgentRun.lease_expires_at.is_not(None),
                AgentRun.lease_expires_at < now,
            ]
            if mine:
                conditions.append(AgentRun.id.not_in(mine))
            stmt = (
                select(AgentRun)
                .where(*conditions)
                .with_for_update(skip_locked=True)
                .limit(20)
            )
            runs = (await session.execute(stmt)).scalars().all()
            for run in runs:
                attempts = (run.attempts or 0) + 1
                run.attempts = attempts
                if attempts >= (run.max_attempts or 3):
                    run.status = "failed"
                    run.last_error = "Lease expired; worker presumed dead. Out of attempts."
                    run.finished_at = now
                    if run.file_id:
                        logger.warning(f"Run {run.id} abandoned permanently; marking file {run.file_id} failed")
                else:
                    run.status = "queued"
                    run.locked_by = None
                    run.locked_at = None
                    run.lease_expires_at = None
                    run.last_error = "Lease expired; worker presumed dead. Requeued."
                run.updated_at = now

            if runs:
                logger.warning(f"Reclaimed {len(runs)} run(s) with expired leases")
                emit("lease_reclaimed", count=len(runs))
            await session.commit()

            # Files whose run was permanently abandoned should not sit in a
            # perpetual "extracting" state in the UI.
            for run in runs:
                if run.status == "failed" and run.file_id:
                    try:
                        await update_file_status(int(run.file_id), "failed", error="Processing was interrupted")
                    except Exception:
                        logger.debug(f"Could not mark file {run.file_id} failed", exc_info=True)

            return len(runs)
    except Exception as e:
        logger.error(f"Error reclaiming expired runs: {e}")
        return 0


async def fetch_pending_runs(limit: int = 10) -> List[Tuple[uuid.UUID, Optional[int]]]:
    """Claim up to `limit` queued runs, each lane up to its own size.

    Candidates are read in priority order, then filtered against the lane and
    the per-person count. Within a priority, whoever waited longest since their
    last turn goes first. Rows we decline are simply left untouched, so they
    stay queued and remain available to this worker's next pass or another
    worker.
    """
    if limit <= 0:
        return []
    try:
        from sqlalchemy import func, or_, select

        store = get_repository_manager()
        worker_id = os.getenv("WORKER_ID") or str(os.getpid())

        async with store.agent_run_repo.get_async_session() as session:
            now = datetime.utcnow()
            due = (AgentRun.status == "queued",
                   or_(AgentRun.run_after.is_(None), AgentRun.run_after <= now))
            # Only each person's first few of each kind: a folder of a thousand
            # files must not fill the whole look and hide everyone behind it.
            turns = select(
                AgentRun.id,
                func.row_number().over(
                    partition_by=(AgentRun.run_type, AgentRun.user_id),
                    order_by=(AgentRun.priority.asc(), AgentRun.created_at.asc()),
                ).label("n"),
            ).where(*due).subquery()
            stmt = (
                select(AgentRun)
                .where(*due, AgentRun.id.in_(
                    select(turns.c.id).where(turns.c.n <= max(MAX_RUNS_PER_USER, *LANES.values()))))
                .order_by(AgentRun.priority.asc(), AgentRun.created_at.asc())
                .with_for_update(skip_locked=True)
                .limit(200)
            )

            res = await session.execute(stmt)
            waiting = list(res.scalars().all())

            # Seeded from what is already claimed here.
            in_lane = {lane: 0 for lane in LANES}
            theirs: Dict[Tuple[str, Optional[int]], int] = {}
            for lane, uid in claimed_runs.values():
                in_lane[lane] += 1
                theirs[(lane, uid)] = theirs.get((lane, uid), 0) + 1
            claimed: List[Tuple[uuid.UUID, Optional[int]]] = []
            taken: Dict[uuid.UUID, Tuple[str, Optional[int]]] = {}
            deferred = 0
            while waiting and len(claimed) < limit:
                # min keeps the first of equals, so created_at still decides
                # between people who have had no turn.
                run = min(waiting, key=lambda r: (
                    r.priority, last_turn.get((_lane(r.run_type), r.user_id), 0.0)))
                waiting.remove(run)
                lane, uid = _lane(run.run_type), run.user_id
                if in_lane[lane] >= LANES[lane]:
                    continue
                if uid is not None and theirs.get((lane, uid), 0) >= MAX_RUNS_PER_USER:
                    deferred += 1
                    continue
                in_lane[lane] += 1
                theirs[(lane, uid)] = theirs.get((lane, uid), 0) + 1
                last_turn[(lane, uid)] = time.monotonic()

                run.status = "running"
                run.locked_by = str(worker_id)
                run.locked_at = now
                run.started_at = now
                run.lease_expires_at = now + timedelta(minutes=LEASE_MINUTES)
                run.updated_at = now
                claimed.append((run.id, uid))
                taken[run.id] = (lane, uid)

            await session.commit()
            claimed_runs.update(taken)
            if deferred:
                logger.info(f"Deferred {deferred} run(s) whose owner is at the per-user cap of {MAX_RUNS_PER_USER}")
            return claimed
    except Exception as e:
        logger.error(f"Error fetching pending agent runs: {str(e)}")
        return []


async def _run_tracked(run_id: uuid.UUID, user_id: Optional[int]) -> None:
    """Run one job, and give its lane back when it ends."""
    executing_runs.add(run_id)
    keepalive = asyncio.create_task(_hold_lease(run_id))
    try:
        await process_agent_run(run_id)
    except Exception:
        logger.exception(f"Agent run {run_id} raised")
    finally:
        keepalive.cancel()
        executing_runs.discard(run_id)
        claimed_runs.pop(run_id, None)


async def _work_announced(payload: Dict[str, Any]) -> None:
    """Somebody queued a run. Wake the loop.

    The run id in the payload is deliberately ignored. The loop claims work
    under `SELECT ... FOR UPDATE SKIP LOCKED` in priority order, which is what
    keeps two workers off the same row and keeps one tenant from starving
    another. Chasing the announced id directly would sidestep all of it. The
    message means "look now", nothing more.
    """
    work_available.set()


async def worker_loop() -> None:
    """Claim work continuously, topping up to capacity as jobs finish.

    The previous version fetched a batch and then waited on ALL_COMPLETED before
    polling again, which made the whole batch move at the speed of its slowest
    member. A chat question claimed alongside a 500-page PDF could not even be
    looked at until that PDF finished, and no new work was picked up in the
    meantime, so priority ordering never got a chance to matter. Now the loop
    wakes the moment any job finishes and immediately refills the freed slot.

    It also wakes the moment work is announced over Redis, which is what
    removes the idle wait: previously a question asked while the worker had
    nothing to do sat for up to POLL_INTERVAL seconds before anything started.
    POLL_INTERVAL stays as the safety net for an announcement nobody was
    listening for, so the worst case is what the whole system used to do.
    """
    last_reclaim = 0.0
    while not shutdown_event.is_set():
        try:
            _touch_heartbeat()

            # Return abandoned runs to the queue periodically.
            since = time.monotonic() - last_reclaim
            if last_reclaim and since > LOOP_STALL_SECONDS:
                # Nothing on this loop ran for that long. Timers, lease
                # renewals and notifications were all late by about this much.
                logger.warning(f"Worker loop stalled for {since:.0f}s (machine asleep or process paused?)")
                emit("worker_loop_stalled", seconds=round(since))
            if since > RECLAIM_INTERVAL:
                await reclaim_expired_runs()
                last_reclaim = time.monotonic()

            # Cleared here so the flag only ever means "announcements this
            # iteration has not acted on yet". One that lands during the fetch
            # below leaves it set, and the wait then returns at once.
            #
            # This comment used to claim that clearing after the wait instead
            # would swallow an announcement and cost a full poll interval. That
            # is wrong, and it was checked by making the change and watching
            # the tests stay green: every wake is followed by a fetch at the
            # top of the next iteration, so a swallowed announcement costs one
            # wasted fetch and no latency. Kept here for adjacency to the fetch
            # it describes, not because it is guarding a race.
            work_available.clear()

            capacity = MAX_INFLIGHT - len(running_tasks)
            if capacity > 0:
                claimed = await fetch_pending_runs(limit=capacity)
                if claimed and not llm_service.MODEL_ACCESS_KEY:
                    # A key entered on the setup page after this worker
                    # started. Read only while there is none: one query.
                    await install.apply(get_repository_manager())
                if claimed:
                    logger.info(
                        f"Claimed {len(claimed)} run(s); in-flight {len(running_tasks)}/{MAX_INFLIGHT}"
                    )
                for run_id, uid in claimed:
                    task = asyncio.create_task(_run_tracked(run_id, uid))
                    running_tasks.add(task)
                    task.add_done_callback(running_tasks.discard)

            # One wait covers both reasons to wake: a job finished and freed a
            # slot, or new work was announced. At capacity the announcement is
            # not interesting yet, but waking on it is harmless, because the
            # next fetch simply claims nothing.
            # A stop request wakes it too. Without it an idle worker slept out
            # the rest of POLL_INTERVAL (up to 30 s) after SIGTERM, past
            # Docker's 10 s grace, and was killed instead of stopping cleanly
            # (seen 2026-12-17: 25 s to stop with -t 30, exit 137 with -t 10).
            waiters = set(running_tasks)
            announcement = asyncio.create_task(work_available.wait())
            stopping = asyncio.create_task(shutdown_event.wait())
            waiters.update((announcement, stopping))
            try:
                await asyncio.wait(
                    waiters,
                    timeout=POLL_INTERVAL,
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                # Nothing else awaits these tasks, so an uncancelled one left
                # behind on every iteration is a slow leak.
                for waiter in (announcement, stopping):
                    if not waiter.done():
                        waiter.cancel()

        except Exception as e:
            logger.exception(f"Error in worker loop: {str(e)}")
            await asyncio.sleep(POLL_INTERVAL)


def handle_shutdown(sig, frame):
    """Handle shutdown signals gracefully"""
    logger.info(f"Received shutdown signal {sig}")

    # Set the shutdown event to stop creating new tasks
    shutdown_event.set()

    # Note: we're not forcibly cancelling running tasks
    # They will continue processing but no new tasks will be started

    logger.info(f"Waiting for {len(running_tasks)} tasks to complete...")


async def main():
    """Main entry point for the worker"""
    logger.info(
        "Starting SynText AI Worker "
        f"(queries={QUERY_CONCURRENCY}, ingests={INGEST_CONCURRENCY}, "
        f"heavy>={HEAVY_FILE_BYTES // (1024 * 1024)}MB, per-user cap={MAX_RUNS_PER_USER}, "
        f"max in-flight={MAX_INFLIGHT})"
    )
    
    # Register signal handlers with the event loop, not signal.signal: a plain
    # handler runs only when the loop next wakes, and an idle worker's loop can
    # sleep past Docker's 10 s grace, so `docker stop` killed it (2026-12-17).
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, handle_shutdown, sig, None)
        except (NotImplementedError, RuntimeError):     # not on Unix's main thread
            signal.signal(sig, handle_shutdown)
    
    # Preload models to avoid OOM crashes during first file processing
    logger.info("Preloading models...")
    
    # Note: Embedding model preload removed - using HTTP API (Voyage AI)
    # No local model to preload
    logger.info("✅ Using HTTP-based embeddings (Voyage AI) - no model preload needed")

    # Install settings a fresh install keeps in the database: the internal
    # secret and the model key from the setup page (core/install.py).
    try:
        await install.apply(get_repository_manager())
    except Exception:
        logger.exception("Could not read the install settings; using the environment only")

    # Add-ons declare their jobs and event handlers when imported. A broken one
    # is skipped with a log line and never stops the worker (core/addons.py).
    try:
        addons.load_for_worker()
    except Exception:
        logger.exception("Could not load add-ons; running without them")

    # Listen for announcements alongside the loop. This is the fast path only:
    # if it never connects, or dies and stays dead, the loop still polls and
    # the product behaves exactly as it did before this existed.
    listener = asyncio.create_task(listen(WORK_CHANNEL, _work_announced))
    if is_events_enabled():
        logger.info("Waking on announcements as well as polling")
    else:
        logger.info(
            "REDIS_URL is not set, so work is found by polling every %ss", POLL_INTERVAL
        )

    # The homepage demo, when an admin has turned it on. It reads in a process
    # of its own and gives way to every upload (api/demo.py).
    from api import demo
    demo_task = asyncio.create_task(demo.serve(
        get_repository_manager(), lambda: ingest_semaphore._value < INGEST_CONCURRENCY, shutdown_event))

    # A watched folder, when an owner has chosen a workspace for it (api/watch.py).
    from api import watch
    watch_task = asyncio.create_task(watch.serve(get_repository_manager(), shutdown_event))

    # Start the worker loop
    try:
        await worker_loop()

    except Exception as e:
        logger.exception(f"Fatal error in worker: {str(e)}")

    finally:
        # listen() blocks on the next message and exits only on cancellation.
        listener.cancel()
        try:
            await listener
        except asyncio.CancelledError:
            pass

        shutdown_event.set()
        await asyncio.gather(demo_task, watch_task, return_exceptions=True)

        # Wait for remaining tasks to complete on shutdown
        if running_tasks:
            logger.info(f"Waiting for {len(running_tasks)} tasks to complete...")
            await asyncio.wait(running_tasks)

        # Clean up shared database resources
        logger.info("Cleaning up shared database resources...")
        from api.repositories.async_base_repository import cleanup_shared_db_resources
        await cleanup_shared_db_resources()
        from api.services.llm_service import aclose_client
        await aclose_client()
        await aclose_events()

        logger.info("SynText AI Worker shutdown complete")


if __name__ == "__main__":
    # Run the main async function
    asyncio.run(main())
