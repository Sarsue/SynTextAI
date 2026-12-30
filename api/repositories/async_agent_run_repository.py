"""Async AgentRun repository for managing agent run queue operations."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
import uuid

import logging

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from .async_base_repository import AsyncBaseRepository
from ..core.events import announce_work
from ..models import AgentRun as AgentRunORM, File as FileORM

logger = logging.getLogger(__name__)


class AsyncAgentRunRepository(AsyncBaseRepository):
    """Async repository for durable agent run enqueuing."""

    async def why_failed(self, file_ids: List[int]) -> Dict[int, str]:
        """What to tell a person about files that could not be read, where there is something
        plain to say. A technical error stays in the log."""
        if not file_ids:
            return {}
        async with self.get_async_session() as session:
            rows = await session.execute(
                select(AgentRunORM.file_id, AgentRunORM.result).distinct(AgentRunORM.file_id)
                .where(AgentRunORM.file_id.in_(file_ids), AgentRunORM.run_type == "ingest_file")
                .order_by(AgentRunORM.file_id, AgentRunORM.created_at.desc()))
            return {fid: result["plain"] for fid, result in rows if isinstance(result, dict) and result.get("plain")}

    async def retry_ingest(self, file_id: int) -> bool:
        """Queue a failed document to be read again. False when it has not failed.

        The status change is the lock: of two people pressing Retry at once,
        one finds the document already waiting. The new run repeats the last
        one's payload, because that holds what the file row does not (where a
        YouTube link came from). Pages already stored are kept and skipped.
        """
        async with self.get_async_session() as session:
            taken = await session.execute(
                update(FileORM)
                .where(FileORM.id == int(file_id), FileORM.processing_status == "failed")
                .values(processing_status="uploaded"))
            last = (await session.execute(
                select(AgentRunORM)
                .where(AgentRunORM.file_id == int(file_id), AgentRunORM.run_type == "ingest_file")
                .order_by(AgentRunORM.created_at.desc()).limit(1))).scalar_one_or_none()
            if not taken.rowcount or last is None:
                await session.rollback()
                return False
            run = AgentRunORM(
                run_type="ingest_file", agent_name=last.agent_name, agent_version=last.agent_version,
                status="queued", priority=last.priority, max_attempts=last.max_attempts, attempts=0,
                payload={k: v for k, v in (last.payload or {}).items() if k != "outage_waits"},
                user_id=last.user_id, workspace_id=last.workspace_id, file_id=int(file_id))
            session.add(run)
            await session.flush()
            run_id = str(run.id)
            await session.commit()
        await announce_work(run_id)
        return True

    async def enqueue_run(
        self,
        *,
        run_type: str,
        agent_name: str,
        agent_version: Optional[str],
        payload: Dict[str, Any],
        user_id: Optional[int] = None,
        workspace_id: Optional[int] = None,
        file_id: Optional[int] = None,
        chat_history_id: Optional[int] = None,
        priority: int = 100,
        max_attempts: int = 3,
    ) -> Optional[str]:
        async with self.get_async_session() as session:
            try:
                run = AgentRunORM(
                    run_type=run_type,
                    agent_name=agent_name,
                    agent_version=agent_version,
                    status="queued",
                    priority=priority,
                    payload=payload,
                    user_id=user_id,
                    workspace_id=workspace_id,
                    file_id=file_id,
                    chat_history_id=chat_history_id,
                    max_attempts=max_attempts,
                    attempts=0,
                )
                session.add(run)
                await session.flush()
                run_id = str(run.id)
                await session.commit()

                # Tap the worker on the shoulder, strictly after the commit.
                # Before it, the worker can wake, run its SELECT against a row
                # that is not visible yet, find nothing, and go back to sleep,
                # so the job then waits out the full poll interval anyway. See
                # core/events.py. Never raises: a missed announcement costs
                # seconds, and the poll still picks the run up.
                await announce_work(run_id)
                return run_id
            except IntegrityError as e:
                await session.rollback()
                logger.error(f"Integrity error enqueuing agent run: {e}", exc_info=True)
                return None
            except Exception as e:
                await session.rollback()
                logger.error(f"Error enqueuing agent run: {e}", exc_info=True)
                return None

