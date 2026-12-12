"""Save what an add-on makes into a workspace, for add-ons.

Results are ordinary documents: a draft people can read, edit and approve, or
a file that is read, searched and cited like an upload. Never a side store.
"""
from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, status

from api.addon.context import UPLOAD, Context
from api.core.limits import assert_can_create_doc
from api.core.utils import add_document_bytes
from api.ingestion import SUPPORTED_EXTENSIONS

MAX_FILE_BYTES = 100 * 1024 * 1024  # the upload limit for documents (routes/files.py)


async def save_draft(ctx: Context, workspace_id: int, *, title: str, content: str, made_by: str) -> int:
    """Save Markdown as a draft in the workspace, and return its id.

    made_by names the add-on or tool, so people can see where a draft came
    from. A draft is not searched until a person approves it, as with Write.
    """
    await ctx.require(UPLOAD, workspace_id)
    title = (title or "").strip()[:200]
    if not title or not (content or "").strip():
        raise ValueError("save_draft() needs a title and content")
    draft = await ctx.store.draft_repo.create(
        workspace_id=int(workspace_id), created_by=ctx.user_id, title=title,
        prompt=f"Made by {made_by.strip()[:100]}", content=content,
    )
    if not draft:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Could not save the draft")
    await _record(ctx, "draft", int(draft["id"]))
    return int(draft["id"])


async def save_file(ctx: Context, workspace_id: int, *, filename: str, data: bytes,
                    language: Optional[str] = None) -> int:
    """Add a file to the workspace, as if it were uploaded, and return its id.

    Syntext reads it in the background, then it answers questions with
    citations like any upload. Only file types Syntext can read are accepted,
    and a name already in the workspace is refused, as with an upload.
    """
    await ctx.require(UPLOAD, workspace_id)
    filename = (filename or "").strip().replace("/", "_").replace("\\", "_")[:200]
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in SUPPORTED_EXTENSIONS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f"Syntext cannot read .{extension or '?'} files")
    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{filename} is empty")
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=f"{filename} is too large")
    if await ctx.store.file_repo.file_name_exists_in_workspace(int(workspace_id), filename):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=f"{filename} is already in this workspace")
    await assert_can_create_doc(ctx.store, ctx.user_id, workspace_id=int(workspace_id))
    file_id = await add_document_bytes(
        ctx.store, user_id=ctx.user_id, workspace_id=int(workspace_id),
        filename=filename, data=data, language=language,
    )
    if not file_id:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Could not store the file")
    await _record(ctx, "file", file_id)
    return file_id


async def _record(ctx: Context, kind: str, output_id: int) -> None:
    # Inside a job, remember what it made, so a retry or a stop removes it
    # instead of leaving a second copy (api/addon/jobs.py).
    record = getattr(ctx, "record_output", None)
    if record is not None:
        await record(kind, output_id)
