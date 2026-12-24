"""
Async File repository for managing file-related database operations.
"""
from typing import Optional, List, Dict, Any
import logging
from ..core.utils import sanitize_extracted_text
from ..core.events import notify_client
import asyncio

from .async_base_repository import AsyncBaseRepository
from ..models import File as FileORM, Chunk as ChunkORM
from ..models import Segment as SegmentORM

# Import SQLAlchemy async components
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, or_, func, text
from sqlalchemy.exc import IntegrityError

import json
import os
import re
import requests

from api.core.websocket_manager import websocket_manager

logger = logging.getLogger(__name__)

# Read once, here, so every row written in this process agrees. Imported lazily
# inside the module rather than at import time would risk two chunks in one
# batch disagreeing if the setting changed underneath them.
from ..services.llm_service import MODEL_EMBEDDING_ID as CURRENT_EMBEDDING_MODEL


def _serialize_file(file_orm) -> Dict[str, Any]:
    """One file row as a dict, for every caller that returns one.

    Extracted 2026-08-26. get_file_by_id and get_file_by_name held byte-identical
    copies of this, so adding the currency fields to one would have left the
    other answering an older shape of the same question.
    """
    return {
        'id': file_orm.id,
        'user_id': file_orm.user_id,
        'file_name': file_orm.file_name,
        'file_url': file_orm.file_url,
        'file_type': file_orm.file_type,
        # Access to a document is decided by its workspace, not by who uploaded
        # it, so callers that authorize a read need this here.
        'workspace_id': file_orm.workspace_id,
        'processing_status': file_orm.processing_status,
        'created_at': file_orm.created_at.isoformat() if file_orm.created_at else None,
        'superseded_by_id': file_orm.superseded_by_id,
    }



class AsyncFileRepository(AsyncBaseRepository):
    """Async repository for file operations."""

    def __init__(self, database_url: str = None):
        """Initialize the async file repository.

        Args:
            database_url: Database connection URL. If None, uses environment variable.
        """
        super().__init__(database_url)

    async def add_file(self, user_id: int, file_name: str, file_url: str, file_size_bytes: Optional[int] = None, workspace_id: Optional[int] = None) -> Optional[int]:
        """Add a new file to the database.

        Args:
            user_id: ID of the user who owns this file
            file_name: Name of the file
            file_url: URL where the file is stored
            file_size_bytes: Size of the file in bytes
            workspace_id: ID of the workspace this file belongs to

        Returns:
            int: The ID of the newly created file, or None if creation failed
        """
        async with self.get_async_session() as session:
            try:
                file_orm = FileORM(
                    user_id=user_id,
                    file_name=file_name,
                    file_url=file_url,
                    processing_status="uploaded",  # Explicitly set status to ensure it's not None
                    file_size_bytes=file_size_bytes,
                    workspace_id=workspace_id,
                )
                session.add(file_orm)
                await session.flush()
                file_id = file_orm.id
                await session.commit()
                logger.info(f"Added new file {file_name} (ID: {file_id}) for user {user_id}")
                return file_id
            except IntegrityError as e:
                await session.rollback()
                logger.error(f"Integrity error adding file {file_name}: {e}", exc_info=True)
                return None
            except Exception as e:
                await session.rollback()
                logger.error(f"Error adding file {file_name}: {e}", exc_info=True)
                return None

    async def stored_page_numbers(self, file_id: int) -> set:
        """Which pages of this file are already in the database.

        This is what makes a re-run resume instead of starting again. A batch
        is written in one transaction, so a page either has its segment or it
        has nothing: there is no half-written page to detect. That is why this
        can be answered from `segments` alone, with no progress column to keep
        in step with reality and no migration.
        """
        async with self.get_async_session() as session:
            rows = await session.execute(
                select(SegmentORM.page_number).where(SegmentORM.file_id == int(file_id))
            )
            return {r for (r,) in rows.all() if r is not None}

    async def embeddings_for_hashes(self, file_id: int, hashes: List[str]) -> Dict[str, Any]:
        """Vectors this organization has already paid to compute.

        Embedding is a pure function of its input, so the same text always has
        the same vector and computing it twice is money for nothing. The common
        cases are a customer re-uploading a corrected document and boilerplate
        that repeats across many files.

        **Scoped to the organization that owns `file_id`, on purpose.** Reusing
        another tenant's vector would leak nothing: the caller already holds the
        text, and the vector is derived from it with no other input. But a cache
        that crosses tenants is a thing somebody has to keep proving is safe
        every time this code is touched, and nearly all the saving is a customer
        re-uploading their own document. The narrow version buys most of the
        benefit and none of the argument.

        Returns {hash: embedding} for whatever was found, which may be empty.
        """
        if not hashes:
            return {}

        async with self.get_async_session() as session:
            rows = await session.execute(
                text(
                    """
                    WITH owner AS (
                      SELECT w.organization_id AS org
                      FROM files f
                      JOIN workspaces w ON w.id = f.workspace_id
                      WHERE f.id = :file_id
                    )
                    SELECT DISTINCT ON (c.content_hash) c.content_hash, c.embedding
                    FROM chunks c
                    JOIN files f ON f.id = c.file_id
                    JOIN workspaces w ON w.id = f.workspace_id
                    WHERE c.content_hash = ANY(:hashes)
                      AND c.embedding IS NOT NULL
                      AND w.organization_id = (SELECT org FROM owner)
                    """
                ),
                {"file_id": int(file_id), "hashes": list(hashes)},
            )
            found = {}
            for content_hash, embedding in rows.all():
                if embedding is None:
                    continue
                # pgvector hands this back as a string on a raw query.
                if isinstance(embedding, str):
                    embedding = [float(x) for x in embedding.strip("[]").split(",") if x]
                found[content_hash] = list(embedding)
            return found

    async def update_file_with_chunks(
        self,
        user_id: int,
        filename: str,
        file_type: str,
        extracted_data: List[Dict],
        file_id: Optional[int] = None,
        mark_processed: bool = True,
    ) -> bool:
        """Store processed file data with embeddings, segments, and metadata.

        Args:
            user_id: ID of the user who owns the file
            filename: Name of the file
            file_type: Type of file (pdf, video, etc.)
            extracted_data: Processed data containing chunks and embeddings
            mark_processed: Whether this call finishes the document. False when
                storing one batch of a larger file, because a 500-page PDF that
                says "processed" after its first fifty pages is worse than one
                that says nothing: the file list shows it ready and the rest
                never arrives visibly.

        Returns:
            bool: True if successful, False otherwise
        """
        async with self.get_async_session() as session:
            file = None
            try:
                # Get or create the file record
                if file_id is not None:
                    file = await session.get(FileORM, int(file_id))
                else:
                    # Filename is not unique (e.g. repeated YouTube URLs). Select newest match.
                    stmt = (
                        select(FileORM)
                        .where(and_(FileORM.user_id == user_id, FileORM.file_name == filename))
                        .order_by(FileORM.created_at.desc())
                        .limit(1)
                    )
                    result = await session.execute(stmt)
                    file = result.scalars().first()

                if not file:
                    file = FileORM(
                        user_id=user_id,
                        file_name=filename,
                        file_url="",
                        file_type=file_type,
                        processing_status="processed" if mark_processed else "embedding",
                    )
                    session.add(file)
                    await session.flush()
                else:
                    file.file_type = file_type
                    if mark_processed:
                        file.processing_status = "processed"

                # What was already here before this call, so the check at the
                # end measures what *this* call stored. Comparing against the
                # file's total would pass trivially on every batch after the
                # first, which is exactly when a silent partial write would
                # start being possible.
                already_stored = (await session.execute(
                    select(func.count(ChunkORM.id)).where(ChunkORM.file_id == file.id)
                )).scalar() or 0

                # Every processor emits a flat list of retrieval units:
                #   {'text': str, 'page_num': int, 'embedding': list[float], ...}
                #
                # This previously read them as segments carrying nested chunks,
                # a shape nothing produces. The result was silent and total: each
                # unit became a segment whose content was '' because the text is
                # under 'text' not 'content', the real text and the embedding
                # were swept into meta_data, and because no item had a 'chunks'
                # key, zero chunks were written. Files were marked processed with
                # nothing searchable behind them, so retrieval matched nothing
                # and chat could not answer from any document ever uploaded.
                #
                # Retrieval joins chunks to segments, taking the vector from the
                # chunk and the text from the segment, so each unit must produce
                # exactly one of each.
                expected = 0
                # Grouped by page, because the page is the citation unit and
                # the chunks under it are the retrieval units. These used to be
                # the same object: one segment and one chunk per unit, so a
                # page-sized chunk was cited and retrieved as one thing. The
                # 400-token splitter now produces two or three chunks per page,
                # and all of them must hang off that page's single segment or a
                # citation would name a fragment rather than something a reader
                # can open.
                by_page: Dict[Any, List[Dict[str, Any]]] = {}
                order: List[Any] = []
                for unit in extracted_data:
                    key = unit.get('page_num') or unit.get('page_number')
                    if key not in by_page:
                        by_page[key] = []
                        order.append(key)
                    by_page[key].append(unit)

                for page_key in order:
                    units = by_page[page_key]
                    # Sanitized here as well as at extraction: any processor can
                    # produce a byte Postgres will not take, and one such byte
                    # fails the whole transaction and marks a perfectly good
                    # document as failed.
                    #
                    # The page's own text where the processor supplied it.
                    # Joining the chunks back together would repeat their
                    # overlap, so the page would read with duplicated sentences
                    # everywhere a chunk boundary fell.
                    page_text = sanitize_extracted_text(
                        units[0].get('page_text')
                        or "\n".join(u.get('text') or u.get('content') or '' for u in units)
                    )
                    chunk_units = [
                        u for u in units
                        if sanitize_extracted_text(u.get('text') or u.get('content') or '').strip()
                    ]
                    if not page_text.strip() or not chunk_units:
                        continue

                    meta = {
                        k: v for k, v in units[0].items()
                        if k not in ('text', 'content', 'page_num', 'page_number',
                                     'embedding', 'chunks', 'page_text')
                    }
                    segment = SegmentORM(
                        file_id=file.id,
                        content=page_text,
                        page_number=page_key,
                    )
                    if meta:
                        segment.meta_data = meta
                    session.add(segment)
                    await session.flush()

                    for u in chunk_units:
                        embedding = u.get('embedding')
                        if embedding is None:
                            # A chunk with no vector can never be retrieved, so
                            # it is not a silent partial success.
                            logger.error(f"Chunk for {filename} has no embedding; aborting store")
                            await session.rollback()
                            return False

                        session.add(ChunkORM(
                            file_id=file.id,
                            segment_id=segment.id,
                            content=sanitize_extracted_text(
                                u.get('text') or u.get('content') or ''
                            ),
                            embedding=embedding,
                            # Which model produced that vector. A vector only
                            # means anything beside other vectors from the same
                            # model, and mixing them errors nowhere: same
                            # dimensions, happy distance calculation, confident
                            # answer from whatever landed nearest. Written down
                            # so the next change of model is a column
                            # comparison rather than something somebody has to
                            # remember to go looking for.
                            embedding_model=CURRENT_EMBEDDING_MODEL,
                            # What was embedded, so the next document holding
                            # this same text can reuse the vector instead of
                            # buying it again.
                            content_hash=u.get('content_hash'),
                        ))
                        expected += 1

                await session.commit()

                # Assert the rows actually landed. The original failure reported
                # success while writing nothing retrievable, so trust the
                # database rather than the absence of an exception.
                stored = (await session.execute(
                    select(func.count(ChunkORM.id)).where(ChunkORM.file_id == file.id)
                )).scalar() or 0
                if stored - already_stored < expected:
                    logger.error(
                        f"Stored {stored - already_stored} chunks for {filename} "
                        f"but expected {expected}"
                    )
                    return False

                logger.info(
                    f"Stored {stored - already_stored} chunks and segments for "
                    f"{filename} (ID: {file.id}), {stored} in total"
                )
                return True
            except IntegrityError as e:
                await session.rollback()
                error_msg = f"Integrity error updating file {filename} with chunks: {str(e)[:1000]}"
                logger.error(error_msg, exc_info=True)
                if file:
                    file.processing_status = "failed"
                    await session.commit()
                return False
            except Exception as e:
                await session.rollback()
                error_msg = f"Error updating file {filename} with chunks: {str(e)[:1000]}"
                logger.error(error_msg, exc_info=True)
                if file:
                    file.processing_status = "failed"
                    await session.commit()
                return False

    async def get_files_for_user(
        self,
        user_id: int,
        skip: int = 0,
        limit: int = 10,
        workspace_id: int = None,
        accessible_workspace_ids: Optional[List[int]] = None,
    ) -> Dict[str, Any]:
        """Get paginated files visible to a user.

        Visibility follows the *workspace*, not the uploader. This previously
        filtered on files.user_id, so an invited staff member saw none of the
        workspace's documents: the rows belong to whoever uploaded them, which
        is normally the owner. Files with no workspace stay private to their
        uploader, which is how pre-workspace uploads behave.

        Args:
            user_id: ID of the requesting user
            skip: Number of records to skip (for pagination)
            limit: Maximum number of records to return (for pagination)
            workspace_id: Restrict to a single workspace. The caller must have
                already authorized access to it.
            accessible_workspace_ids: Every workspace the user may read. Required
                to see workspaces owned by someone else when workspace_id is not
                given.

        Returns:
            Dict: {
                'items': List[Dict],  # List of file records with metadata
                'total': int,         # Total number of visible files
                'page': int,          # Current page number (1-based)
                'page_size': int      # Number of items per page
            }
        """
        async with self.get_async_session() as session:
            try:
                # Build base query conditions
                if workspace_id is not None:
                    # Caller authorized this workspace, so scope purely to it.
                    conditions = [FileORM.workspace_id == workspace_id]
                elif accessible_workspace_ids:
                    # Everything in the user's workspaces, plus their own
                    # workspace-less files.
                    conditions = [
                        or_(
                            FileORM.workspace_id.in_(accessible_workspace_ids),
                            and_(FileORM.workspace_id.is_(None), FileORM.user_id == user_id),
                        )
                    ]
                else:
                    conditions = [FileORM.user_id == user_id]
                
                # Get total count
                stmt = select(func.count(FileORM.id)).where(*conditions)
                result = await session.execute(stmt)
                total = result.scalar() or 0

                # Get paginated results
                stmt = select(
                    FileORM.id,
                    FileORM.file_name,
                    FileORM.file_url,
                    FileORM.created_at,
                    FileORM.processing_status,
                    FileORM.file_type,
                    FileORM.workspace_id,
                    FileORM.superseded_by_id,
                    FileORM.language,
                ).where(*conditions).order_by(FileORM.created_at.desc()).offset(skip).limit(limit)
                result = await session.execute(stmt)
                files = result.fetchall()

                items = [
                    {
                        "id": file.id,
                        "file_name": file.file_name,
                        "name": file.file_name,
                        "file_url": file.file_url,
                        "publicUrl": file.file_url,
                        "processing_status": file.processing_status,
                        "file_type": file.file_type,
                        "workspace_id": file.workspace_id,
                        "created_at": file.created_at.isoformat() if file.created_at else None,
                        # Present so the list can mark a document as replaced.
                        # Retrieval already skips these; without it here a
                        # customer sees the document sitting in the list and
                        # cannot tell why it is never cited.
                        "superseded_by_id": file.superseded_by_id,
                        # ISO 639-1, detected at ingest; None if unknown.
                        "language": file.language,
                    }
                    for file in files
                ]

                return {
                    'items': items,
                    'total': total,
                    'page': (skip // limit) + 1,
                    'page_size': limit
                }

            except Exception as e:
                logger.error(f"Error getting files for user {user_id}: {e}", exc_info=True)
                return {'items': [], 'total': 0, 'page': 1, 'page_size': limit}

    async def count_files_for_user(self, user_id: int) -> int:
        """Return the total number of files owned by a user."""
        async with self.get_async_session() as session:
            try:
                stmt = select(func.count(FileORM.id)).where(FileORM.user_id == user_id)
                result = await session.execute(stmt)
                return int(result.scalar() or 0)
            except Exception as e:
                logger.error(f"Error counting files for user {user_id}: {e}", exc_info=True)
                return 0

    async def total_storage_bytes_for_user(self, user_id: int) -> int:
        """Return total recorded storage usage in bytes for a user based on file_size_bytes."""
        async with self.get_async_session() as session:
            try:
                stmt = select(func.coalesce(func.sum(FileORM.file_size_bytes), 0)).where(FileORM.user_id == user_id)
                result = await session.execute(stmt)
                total = result.scalar()
                return int(total or 0)
            except Exception as e:
                logger.error(f"Error summing storage bytes for user {user_id}: {e}", exc_info=True)
                return 0

    async def delete_file_entry(self, file_id: int) -> bool:
        """Delete a file and all associated data.

        Authorization is the route's job, not this method's. Matching on
        user_id here meant deletion was scoped to whoever happened to upload the
        document: an owner could not remove one an admin had added, and a
        document left behind by a deleted account carries user_id NULL, so it
        matched nobody and could never be deleted at all.

        Args:
            file_id: ID of the file to delete

        Returns:
            bool: True if deletion was successful, False otherwise
        """
        async with self.get_async_session() as session:
            try:
                stmt = select(FileORM).where(FileORM.id == file_id)
                result = await session.execute(stmt)
                file_obj = result.scalar_one_or_none()

                if not file_obj:
                    logger.warning(f"File {file_id} not found")
                    return False

                # Delete the file (cascade should handle related entities)
                await session.delete(file_obj)
                await session.commit()
                logger.info(f"Successfully deleted file {file_id} with cascade")
                return True

            except Exception as e:
                await session.rollback()
                error_msg = f"Error deleting file {file_id}: {str(e)[:1000]}"
                logger.error(error_msg, exc_info=True)
                try:
                    await session.execute(text("DELETE FROM chunks WHERE file_id = :file_id"), {"file_id": file_id})
                    await session.execute(text("DELETE FROM segments WHERE file_id = :file_id"), {"file_id": file_id})
                    await session.execute(text("DELETE FROM files WHERE id = :file_id"), {"file_id": file_id})
                    await session.commit()
                    logger.info(f"Successfully deleted file {file_id} using manual SQL deletion")
                    return True
                except Exception as sql_error:
                    error_msg = f"SQL fallback error deleting file {file_id}: {str(sql_error)[:1000]}"
                    logger.error(error_msg, exc_info=True)
                    return False

    # query_chunks_by_embedding used to live here. Nothing called it. It
    # predated pgvector: it selected every chunk belonging to a user, pulled all
    # of their embeddings into Python, and computed cosine distance in a loop
    # with scipy. hybrid_search does the same job in the database, against an
    # index, scoped by workspace rather than by uploader. Deleting it also took
    # numpy and scipy out of the API's dependencies, which were carried solely
    # for those four lines.

    async def get_file_pages(self, file_id: int) -> List[Dict[str, Any]]:
        """Every page of a document, in order, as extracted.

        The segment is the page, so this is the page text and nothing else: not
        the chunks, which overlap and would repeat sentences at every boundary.
        """
        async with self.get_async_session() as session:
            try:
                rows = (await session.execute(
                    text("""SELECT page_number, content FROM segments
                            WHERE file_id = :fid
                            ORDER BY page_number NULLS LAST, id"""),
                    {"fid": int(file_id)},
                )).all()
                return [
                    {"page_number": r[0], "content": r[1] or ""}
                    for r in rows
                ]
            except Exception as e:
                logger.error(f"Could not read pages for file {file_id}: {e}")
                return []

    async def read_page_for(
        self,
        *,
        user_id: int,
        file_id: int,
        page_number: int,
        workspace_id: Optional[int] = None,
        accessible_workspace_ids: Optional[List[int]] = None,
    ) -> Optional[Dict[str, Any]]:
        """One whole page, shaped like a search result, if this reader may see it.

        For the agents' read_page tool: a passage is a piece of a page, and a
        table or a clause often runs past the piece that matched. The ids come
        from a model, so the page is scoped exactly as hybrid_search scopes a
        search, and a page outside the reader's workspaces is simply not found.
        """
        if workspace_id is not None:
            scope = "f.workspace_id = :workspace_id"
        elif accessible_workspace_ids:
            scope = ("(f.workspace_id = ANY(:accessible_workspace_ids)"
                     " OR (f.workspace_id IS NULL AND f.user_id = :user_id))")
        else:
            scope = "f.user_id = :user_id"
        async with self.get_async_session() as session:
            try:
                row = (await session.execute(
                    text("""SELECT s.id, s.file_id, s.page_number, s.content, s.meta_data,
                                   f.file_name, f.file_url
                            FROM segments s JOIN files f ON f.id = s.file_id
                            WHERE s.file_id = :file_id AND s.page_number = :page AND """ + scope + """
                            ORDER BY s.id LIMIT 1"""),
                    {"file_id": int(file_id), "page": int(page_number), "user_id": user_id,
                     "workspace_id": workspace_id,
                     "accessible_workspace_ids": list(accessible_workspace_ids or [])},
                )).first()
                if row is None:
                    return None
                return {
                    "segment_id": row.id, "file_id": row.file_id, "page_number": row.page_number,
                    "content": row.content or "", "meta_data": row.meta_data or {},
                    "file_name": row.file_name, "file_url": row.file_url,
                }
            except Exception as e:
                logger.error(f"Could not read page {page_number} of file {file_id}: {e}")
                return None

    async def figure_urls(self, file_id: int) -> List[str]:
        """Where the pictures of this document's diagram pages are stored."""
        async with self.get_async_session() as session:
            rows = (await session.execute(
                text("SELECT DISTINCT coalesce(meta_data->'flags'->>'figure_url', meta_data->>'figure_url') "
                     "FROM segments WHERE file_id = :fid"), {"fid": int(file_id)})).scalars().all()
        return [url for url in rows if url]

    async def get_page_figure(self, file_id: int, page_number: int) -> Optional[str]:
        """The stored picture of one page, if that page had one.

        Read from the segment's meta_data rather than derived from the file id
        and page number. The path is predictable, so it could be built without
        asking, but then the endpoint would happily sign a URL for a figure that
        was never stored and hand the reader a 404 from object storage instead
        of an honest answer from us.
        """
        async with self.get_async_session() as session:
            try:
                row = (await session.execute(
                    text("""SELECT meta_data FROM segments
                            WHERE file_id = :fid AND page_number = :pg
                            LIMIT 1"""),
                    {"fid": int(file_id), "pg": int(page_number)},
                )).first()
            except Exception as e:
                logger.error(f"Could not read figure for {file_id} p{page_number}: {e}")
                return None
        meta = (row[0] if row else None) or {}
        if isinstance(meta, dict):
            flags = meta.get("flags") if isinstance(meta.get("flags"), dict) else meta
            url = flags.get("figure_url") if isinstance(flags, dict) else None
            return url if isinstance(url, str) and url else None
        return None

    async def set_document_currency(
        self,
        file_id: int,
        *,
        superseded_by_id: Optional[int] = None,
        set_superseded_by: bool = False,
    ) -> bool:
        """Record when a document became true, and what replaced it.

        The two `set_*` flags exist because None is a meaningful value here:
        clearing a supersede link is how a customer says "this document is
        current again", and it has to be distinguishable from "the caller did
        not mention that field".

        Returns False rather than raising when the file is gone. The route has
        already authorized both files by workspace; this does not re-check that,
        and must not be called from anywhere that has not.
        """
        async with self.get_async_session() as session:
            try:
                stmt = select(FileORM).where(FileORM.id == int(file_id))
                file_orm = (await session.execute(stmt)).scalar_one_or_none()
                if not file_orm:
                    return False
                if set_superseded_by:
                    file_orm.superseded_by_id = superseded_by_id
                await session.commit()
                return True
            except Exception as e:
                await session.rollback()
                logger.error(f"Error setting currency on file {file_id}: {e}", exc_info=True)
                return False

    async def supersede_chain_reaches(self, start_id: int, target_id: int) -> bool:
        """Does following "replaced by" from start_id ever arrive at target_id?

        A cycle here is not a curiosity, it is an outage for the documents in
        it: retrieval skips anything with a replacement, so A replaced-by B and
        B replaced-by A means neither can ever be cited again, and nothing in
        the product would say why. Callers refuse the link when this is True.

        Bounded, because a corrupt chain must not spin forever. A workspace with
        a legitimate revision history longer than this does not exist.
        """
        seen = set()
        current = int(start_id)
        async with self.get_async_session() as session:
            for _ in range(64):
                if current == int(target_id):
                    return True
                if current in seen:
                    return True
                seen.add(current)
                nxt = (
                    await session.execute(
                        select(FileORM.superseded_by_id).where(FileORM.id == current)
                    )
                ).scalar_one_or_none()
                if nxt is None:
                    return False
                current = int(nxt)
        # Ran out of hops without terminating, which is itself a broken chain.
        return True

    async def get_file_by_id(self, file_id: int) -> Optional[Dict[str, Any]]:
        """Get a file record by ID.

        Args:
            file_id: ID of the file

        Returns:
            Dict: File record if found, None otherwise
        """
        async with self.get_async_session() as session:
            try:
                stmt = select(FileORM).where(FileORM.id == file_id)
                result = await session.execute(stmt)
                file_orm = result.scalar_one_or_none()
                if file_orm:
                    return _serialize_file(file_orm)
                return None
            except Exception as e:
                logger.error(f"Error getting file by ID {file_id}: {e}", exc_info=True)
                return None
    
    async def update_file_workspace(
        self, file_id: int, workspace_id: int, file_url: Optional[str] = None
    ) -> bool:
        """Move a file to another workspace.

        Args:
            file_id: ID of the file to update
            workspace_id: New workspace ID
            file_url: New stored location. Passed together with the workspace
                because the object physically moves with it, and a row whose
                url points at the old workspace's folder would break the
                invariant that a document's path names the workspace it is in.

        Returns:
            bool: True if successful, False otherwise
        """
        async with self.get_async_session() as session:
            try:
                stmt = select(FileORM).where(FileORM.id == file_id)
                result = await session.execute(stmt)
                file = result.scalar_one_or_none()
                
                if not file:
                    logger.warning(f"File {file_id} not found for workspace update")
                    return False
                
                file.workspace_id = workspace_id
                if file_url:
                    file.file_url = file_url
                    # Its pictures moved with it, so their addresses do too.
                    await session.execute(text(
                        "UPDATE segments SET meta_data = regexp_replace(meta_data::text, "
                        ":was, :now, 'g')::json WHERE file_id = :fid AND meta_data::text LIKE '%figure_url%'"),
                        {"was": f"workspaces/[0-9]+/{int(file_id)}-figure-",
                         "now": f"workspaces/{int(workspace_id)}/{int(file_id)}-figure-", "fid": int(file_id)})
                await session.commit()
                logger.info(f"Updated file {file_id} workspace to {workspace_id}")
                return True
                
            except Exception as e:
                await session.rollback()
                logger.error(f"Error updating file {file_id} workspace: {e}", exc_info=True)
                return False

    async def file_name_exists_in_workspace(self, workspace_id: int, file_name: str) -> bool:
        """Is a document by this name already in this workspace?

        Workspace-scoped, not user-scoped. get_file_by_name asks whether *you*
        have a file by that name, which is the wrong question in a folder
        several people share: it would let one person's upload land on top of a
        name somebody else had already used.
        """
        async with self.get_async_session() as session:
            try:
                stmt = select(FileORM.id).where(
                    and_(
                        FileORM.workspace_id == workspace_id,
                        FileORM.file_name == file_name,
                    )
                ).limit(1)
                result = await session.execute(stmt)
                return result.scalar_one_or_none() is not None
            except Exception as e:
                logger.error(
                    f"Error checking name {file_name} in workspace {workspace_id}: {e}",
                    exc_info=True,
                )
                # Say no rather than blocking an upload on a failed lookup. The
                # id in the object path means a duplicate that slips through
                # costs a confusing list entry, not a lost document.
                return False

    async def set_file_url(self, file_id: int, file_url: str) -> bool:
        """Record where a file's bytes ended up.

        Upload happens after the row exists, because the object path is keyed by
        the row id to keep two uploads of the same filename from colliding
        inside a shared workspace folder. The row is therefore briefly urlless,
        and this closes that gap.
        """
        async with self.get_async_session() as session:
            try:
                stmt = select(FileORM).where(FileORM.id == file_id)
                result = await session.execute(stmt)
                file = result.scalar_one_or_none()

                if not file:
                    logger.warning(f"File {file_id} not found for url update")
                    return False

                file.file_url = file_url
                await session.commit()
                return True

            except Exception as e:
                await session.rollback()
                logger.error(f"Error setting url for file {file_id}: {e}", exc_info=True)
                return False

    async def get_file_by_name(self, user_id: int, filename: str) -> Optional[Dict[str, Any]]:
        """Get a file record by user ID and filename.

        Args:
            user_id: ID of the user
            filename: Name of the file

        Returns:
            Dict: File record if found, None otherwise
        """
        async with self.get_async_session() as session:
            try:
                stmt = select(FileORM).where(
                    and_(FileORM.user_id == user_id, FileORM.file_name == filename)
                )
                result = await session.execute(stmt)
                file_orm = result.scalar_one_or_none()
                if file_orm:
                    return _serialize_file(file_orm)
                return None
            except Exception as e:
                logger.error(f"Error getting file by name {filename}: {e}", exc_info=True)
                return None

    async def update_file_type(self, file_id: int, file_type: str) -> bool:
        """Update the file_type of a file.

        Args:
            file_id: ID of the file to update
            file_type: New file type (pdf, youtube, etc.)

        Returns:
            bool: True if update was successful, False otherwise
        """
        async with self.get_async_session() as session:
            try:
                stmt = select(FileORM).where(FileORM.id == file_id)
                result = await session.execute(stmt)
                file_orm = result.scalar_one_or_none()
                if not file_orm:
                    logger.warning(f"File {file_id} not found for type update")
                    return False
                file_orm.file_type = file_type
                await session.commit()
                logger.info(f"Updated file {file_id} type to {file_type}")
                return True
            except Exception as e:
                await session.rollback()
                logger.error(f"Error updating file {file_id} type: {e}", exc_info=True)
                return False

    async def detect_and_store_language(self, file_id: int) -> Optional[str]:
        """Detect the language of a stored document, record it on
        files.language, and index its chunks with that language's word rules.

        Reads the document's own extracted text (segments, in page order), so
        it works the same for every processor and for documents ingested
        before detection existed. Returns the ISO 639-1 code, or None when
        there is too little prose to tell (the column is then left NULL and
        the chunks keep the default rules).

        Setting chunks.ts_config makes Postgres regenerate each chunk's tsv,
        the exact-word index keyword search matches against.
        """
        from ..language.languages import DETECT_SAMPLE_CHARS, detect_language, postgres_config

        async with self.get_async_session() as session:
            rows = await session.execute(
                select(SegmentORM.content)
                .where(SegmentORM.file_id == file_id)
                .order_by(SegmentORM.page_number, SegmentORM.id)
            )
            parts, size = [], 0
            for (content,) in rows:
                if not content:
                    continue
                parts.append(content)
                size += len(content)
                if size >= DETECT_SAMPLE_CHARS:
                    break
            code = await asyncio.to_thread(detect_language, "\n".join(parts))
            if code:
                file_orm = await session.get(FileORM, file_id)
                if file_orm is not None:
                    file_orm.language = code
                await session.execute(
                    text(
                        "UPDATE chunks SET ts_config = CAST(:cfg AS regconfig) "
                        "WHERE file_id = :file_id AND ts_config <> CAST(:cfg AS regconfig)"
                    ),
                    {"cfg": postgres_config(code), "file_id": file_id},
                )
                await session.commit()
            return code

    async def update_file_status(self, file_id: int, status: str) -> bool:
        """Update the processing status of a file.

        Args:
            file_id: ID of the file to update
            status: New processing status

        Returns:
            bool: True if update was successful, False otherwise
        """
        async with self.get_async_session() as session:
            try:
                stmt = select(FileORM).where(FileORM.id == file_id)
                result = await session.execute(stmt)
                file_orm = result.scalar_one_or_none()
                if not file_orm:
                    logger.warning(f"File {file_id} not found for status update")
                    return False
                file_orm.processing_status = status
                user_id = file_orm.user_id
                await session.commit()
                logger.info(f"Updated file {file_id} status to {status}")

                # Straight to the browser when this runs inside the API, which
                # holds the socket. In the worker it is a no-op and notify_client
                # below is the one that matters.
                try:
                    await websocket_manager.send_message(
                        user_id=str(user_id),
                        event_type="file_status_update",
                        data={"file_id": int(file_id), "status": status},
                    )
                except Exception as ws_err:
                    logger.debug(f"WebSocket notify failed for file {file_id} status update: {ws_err}")

                # The shared path: Redis, then an authenticated HTTP fallback.
                # This used to be a hand-rolled POST with no headers, to an
                # endpoint that requires them and answers 403. requests.post
                # does not raise on a 403 and the result was thrown away, so
                # every status change reached the API, was refused, and nobody
                # heard: an upload sat at "extracting" until the page reloaded.
                try:
                    await notify_client(
                        int(user_id),
                        "file_status_update",
                        {"file_id": int(file_id), "status": status},
                    )
                except Exception:
                    logger.debug("Could not announce a file status change", exc_info=True)

                return True
            except Exception as e:
                await session.rollback()
                logger.error(f"Error updating file {file_id} status: {e}", exc_info=True)
                return False

    async def create_file(self, file_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Create a new file record with enhanced error handling and uniqueness checks.

        Args:
            file_data: Dictionary containing file information. `workspace_id` is
                optional but should almost always be given: visibility follows
                the workspace, so a file created without one is reachable by
                nobody, including the owner of the organization it was uploaded
                into. It used to be dropped silently even when passed.

        Returns:
            Dict: Created file record with id and filename, or empty dict if failed
        """
        async with self.get_async_session() as session:
            try:
                logger.debug(f"Creating new file with data: {file_data}")

                # Validate required fields
                required_fields = ['user_id', 'filename', 'file_type', 'status']
                for field in required_fields:
                    if field not in file_data or file_data[field] is None:
                        raise ValueError(f"Missing required field: {field}")

                file_orm = FileORM(
                    user_id=file_data["user_id"],
                    file_name=file_data["filename"],
                    file_url=file_data.get("url", ""),
                    file_type=file_data["file_type"],
                    processing_status=file_data["status"],
                    # Was accepted in the dict and then dropped here, so a
                    # caller that passed it got a document belonging to no
                    # workspace: invisible to every person in the organization,
                    # since visibility follows the workspace and not the
                    # uploader. Silent, because the row is created successfully.
                    workspace_id=file_data.get("workspace_id"),
                )

                session.add(file_orm)
                await session.flush()
                file_id = file_orm.id
                await session.commit()

                logger.info(f"Successfully created file {file_data['filename']} (ID: {file_id}) for user {file_data['user_id']}")
                return {"id": file_id, "filename": file_orm.file_name}

            except IntegrityError as e:
                await session.rollback()
                error_msg = f"Integrity constraint violation creating file {file_data.get('filename', 'unknown')}: {str(e)}"
                logger.error(error_msg, exc_info=True)

                # Check for specific constraint violations
                if "unique constraint" in str(e).lower() or "duplicate key" in str(e).lower():
                    logger.warning(f"File with similar attributes already exists: {file_data}")
                    # Try to find existing file
                    try:
                        stmt = select(FileORM).where(
                            and_(
                                FileORM.user_id == file_data["user_id"],
                                FileORM.file_name == file_data["filename"]
                            )
                        )
                        result = await session.execute(stmt)
                        existing_file = result.scalar_one_or_none()
                        if existing_file:
                            return {"id": existing_file.id, "filename": existing_file.file_name}
                    except Exception as find_error:
                        logger.error(f"Error finding existing file: {find_error}")

                return {}

            except Exception as e:
                await session.rollback()
                error_msg = f"Error creating file {file_data.get('filename', 'unknown')}: {str(e)}"
                logger.error(error_msg, exc_info=True)
                return {}