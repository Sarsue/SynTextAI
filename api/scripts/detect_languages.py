"""Label documents ingested before language detection existed.

Ingest detects a document's language from its extracted text since
2026-12-05 (files.language). Earlier documents have NULL. This reads each
one's stored text, fills it in, and sets its chunks' word rules
(chunks.ts_config) so keyword search matches it in its own language: no re-reading of the PDF, no model calls,
no embeddings, a few milliseconds a document. Documents still processing are
skipped; ingest labels them itself when it finishes.

    docker exec -w /app syntextaiapp-local python -m api.scripts.detect_languages --dry-run
    docker exec -w /app syntextaiapp-local python -m api.scripts.detect_languages
    docker exec -w /app syntextaiapp-local python -m api.scripts.detect_languages --workspace 19588 --all

--all relabels documents that already have a language.
"""
from __future__ import annotations

import argparse
import asyncio

from sqlalchemy import select

from api.models import File as FileORM
from api.repositories.repository_manager import RepositoryManager


async def main(workspace: int | None, relabel: bool, dry_run: bool) -> None:
    repo = RepositoryManager().file_repo
    async with repo.get_async_session() as session:
        q = select(FileORM.id, FileORM.file_name).where(FileORM.processing_status == "processed")
        if workspace is not None:
            q = q.where(FileORM.workspace_id == workspace)
        if not relabel:
            q = q.where(FileORM.language.is_(None))
        files = (await session.execute(q.order_by(FileORM.id))).all()
    print(f"{len(files)} document(s) to label")
    if dry_run:
        for fid, name in files:
            print(f"  {fid} {name}")
        return
    for fid, name in files:
        code = await repo.detect_and_store_language(fid)
        print(f"  {fid} {name}: {code or 'undetermined'}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", type=int)
    ap.add_argument("--all", action="store_true", help="relabel documents that already have a language")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    asyncio.run(main(a.workspace, a.all, a.dry_run))
