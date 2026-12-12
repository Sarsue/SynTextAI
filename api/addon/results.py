"""Save what an add-on makes into a workspace, for add-ons.

Results are ordinary documents: a draft people can read, edit and approve, or
a file that is read, searched and cited like an upload. Never a side store.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status

from api.addon.context import UPLOAD, Context
from api.core.limits import assert_can_create_doc
from api.core.utils import add_document_bytes
from api.ingestion import SUPPORTED_EXTENSIONS

logger = logging.getLogger(__name__)

MAX_FILE_BYTES = 100 * 1024 * 1024  # the upload limit for documents (routes/files.py)


async def save_draft(ctx: Context, workspace_id: int, *, title: str, content: str, made_by: str,
                     request: Optional[str] = None, sources: Optional[List[Dict[str, Any]]] = None) -> int:
    """Save Markdown as a draft in the workspace, and return its id.

    made_by    the add-on or tool, so people can see where a draft came from
    request    what the person asked for, shown with the draft; defaults to
               "Made by <made_by>"
    sources    the passages it was written from, as addon.search returns
               them, so a reader can check it

    A draft is not searched until a person approves it, as with Write. Everyone
    looking at the workspace sees it appear.
    """
    await ctx.require(UPLOAD, workspace_id)
    title = (title or "").strip()[:200]
    if not title or not (content or "").strip():
        raise ValueError("save_draft() needs a title and content")
    # A draft is a document the plan counts, as Write always checked.
    await assert_can_create_doc(ctx.store, ctx.user_id, workspace_id=int(workspace_id))
    draft = await ctx.store.draft_repo.create(
        workspace_id=int(workspace_id), created_by=ctx.user_id, title=title,
        prompt=(request or "").strip()[:2000] or f"Made by {made_by.strip()[:100]}",
        content=content,
        sources=[{"segment": i, "file_id": s.get("file_id"), "file_name": s.get("file_name"),
                  "page_number": s.get("page")} for i, s in enumerate(sources or [], start=1)],
    )
    if not draft:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Could not save the draft")
    await _record(ctx, "draft", int(draft["id"]))
    await _announce_draft(ctx, int(workspace_id), int(draft["id"]))
    return int(draft["id"])


async def _announce_draft(ctx: Context, workspace_id: int, draft_id: int) -> None:
    # The same draft_changed event the drafts routes send, through
    # notify_client so it also works from the worker, which holds no sockets.
    # Never raises: the draft is saved either way.
    try:
        from api.core.events import notify_client
        payload = {"workspace_id": workspace_id, "action": "created", "draft_id": draft_id}
        for member in await ctx.store.workspace_repo.list_members(workspace_id):
            if member.get("user_id") is not None:
                await notify_client(int(member["user_id"]), "draft_changed", payload)
    except Exception:
        logger.warning("Could not announce draft %s", draft_id, exc_info=True)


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


def _cell(value: Any) -> Any:
    # Numbers stay numbers, so an accountant can add up a column; codes with a
    # leading zero ("00123") stay text, or Excel would drop the zeros.
    if isinstance(value, str):
        v = value.strip()
        if v and (v[0] != "0" or v == "0" or v.startswith("0.")) and v.replace(".", "", 1).lstrip("-").isdigit():
            try:
                return int(v) if "." not in v else float(v)
            except ValueError:
                return value
    return value


def _xlsx(sheets: List[Dict[str, Any]]) -> bytes:
    import io

    import openpyxl
    from openpyxl.styles import Font

    book = openpyxl.Workbook()
    book.remove(book.active)
    for sheet in sheets:
        ws = book.create_sheet(title=(str(sheet.get("name") or "Sheet")[:31]).replace("/", "-") or "Sheet")
        for line in sheet.get("note_lines", []):
            ws.append([line])
            ws.cell(row=ws.max_row, column=1).font = Font(italic=True)
        ws.append(list(sheet["headers"]))
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=True)
        for row in sheet["rows"]:
            ws.append([_cell(v) for v in row])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


async def save_table(ctx: Context, workspace_id: int, *, filename: str, sheets: List[Dict[str, Any]]) -> int:
    """Save tables as a new .xlsx in the workspace, and return its file id.

    sheets: [{"name", "headers", "rows", "note_lines"?}], as documents.table
    gives them; note_lines are put above the headers. If the name is taken,
    " (2)", " (3)" and so on is added rather than refused, since a tool cannot
    ask. Then it is read and searched like an upload (save_file).
    """
    import asyncio
    import os

    if not sheets or any("headers" not in s or "rows" not in s for s in sheets):
        raise ValueError("save_table() needs sheets with headers and rows")
    data = await asyncio.to_thread(_xlsx, sheets)
    stem = os.path.splitext((filename or "table").strip())[0][:180] or "table"
    for n in range(1, 50):
        name = f"{stem}.xlsx" if n == 1 else f"{stem} ({n}).xlsx"
        if not await ctx.store.file_repo.file_name_exists_in_workspace(int(workspace_id), name):
            return await save_file(ctx, workspace_id, filename=name, data=data)
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Too many files named {stem}")


async def _record(ctx: Context, kind: str, output_id: int) -> None:
    # Inside a job, remember what it made, so a retry or a stop removes it
    # instead of leaving a second copy (api/addon/jobs.py).
    record = getattr(ctx, "record_output", None)
    if record is not None:
        await record(kind, output_id)
