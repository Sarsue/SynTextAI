"""Read a stored document again with today's ingestion, through the worker.

THE PROBLEM THIS EXISTS FOR

Chunks are made once, at upload, by whatever chunker shipped that day, and
nothing ever remakes them. A chunking fix therefore reaches new uploads and no
existing document. Found 2026-10-15: the HVAC benchmark corpus was chunked on
2026-08-14 and still kept "### PHYSICAL DATA" in its chunk text, which the
chunker has not produced since 2026-08-30 ("Give a heading the content it
heads"). Both benchmarks had been measuring a chunking no customer's new upload
gets.

WHAT IT DOES

For each file: delete its stored pages (segments; their chunks go with them),
forget its saved reading, so the document itself is read and not our copy of it,
and queue the same `ingest_file` run an upload queues, with the payload of the
file's last ingest run. The worker then reads it exactly as a fresh upload
would. Docling reads locally, so the only cost is embeddings, at a fraction of
a cent per document (and none for text this organization has embedded before).

While the run is queued and running, the document answers nothing. Use it on a
quiet workspace, not under a customer's feet.

    docker exec -w /app syntextaiapp-local python -m api.scripts.reingest --workspace 7354 --dry-run
    docker exec -w /app syntextaiapp-local python -m api.scripts.reingest --workspace 7354
    docker exec -w /app syntextaiapp-local python -m api.scripts.reingest --file 911
"""
from __future__ import annotations

import argparse
import asyncio
import logging
from typing import List

from sqlalchemy import text

from api.core.utils import forget_reading
from api.repositories.repository_manager import RepositoryManager

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("reingest")


async def _files(repo, workspace_id, file_ids: List[int]):
    async with repo.get_async_session() as session:
        rows = (await session.execute(
            text(
                """
                SELECT f.id, f.file_name, f.workspace_id, f.file_url,
                       (SELECT r.payload FROM agent_runs r
                         WHERE r.run_type = 'ingest_file' AND r.file_id = f.id
                         ORDER BY r.created_at DESC LIMIT 1) AS payload,
                       (SELECT count(*) FROM segments s WHERE s.file_id = f.id) AS pages,
                       (SELECT count(*) FROM chunks c WHERE c.file_id = f.id) AS chunks
                FROM files f
                WHERE (CAST(:w AS integer) IS NULL OR f.workspace_id = :w)
                  AND (cardinality(CAST(:ids AS integer[])) = 0 OR f.id = ANY(:ids))
                  AND f.superseded_by_id IS NULL
                ORDER BY f.id
                """
            ),
            {"w": workspace_id, "ids": file_ids},
        )).all()
    return rows


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", type=int)
    ap.add_argument("--file", type=int, action="append", default=[])
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if args.workspace is None and not args.file:
        ap.error("name a --workspace or at least one --file")

    store = RepositoryManager()
    rows = await _files(store.file_repo, args.workspace, args.file)
    if not rows:
        logger.info("no such files")
        return 1

    for fid, name, ws, url, payload, pages, chunks in rows:
        if not payload:
            # Nothing to copy: the file came in some other way (a draft, a
            # connector). Upload it again instead.
            logger.info(f"{fid} {name}: no ingest run to repeat, skipped")
            continue
        logger.info(f"{fid} {name}: {pages} pages, {chunks} chunks"
                    + (" (dry run)" if args.dry_run else ", re-reading"))
        if args.dry_run:
            continue
        async with store.file_repo.get_async_session() as session:
            await session.execute(text("DELETE FROM segments WHERE file_id = :f"), {"f": fid})
            await session.commit()
        await forget_reading({"id": fid, "file_url": url})
        # Through the repository, as the worker does: the status is an enum and
        # the file list reads it to show the document as not ready yet.
        await store.file_repo.update_file_status(fid, "processing")
        await store.agent_run_repo.enqueue_run(
            run_type="ingest_file", agent_name="IngestionAgent", agent_version=None,
            # Where the file is now, not where it was at upload: moving a
            # document between workspaces rewrites file_url, and the 2026-12
            # move off GCS left every old payload pointing at a bucket the
            # worker no longer reads (all five HVAC manuals failed to download).
            payload={**payload, "file_url": url, "workspace_id": ws},
            user_id=payload.get("user_id"),
            workspace_id=ws, file_id=fid, priority=200, max_attempts=3,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
