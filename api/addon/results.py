"""Save what an add-on makes into a workspace, for add-ons.

Results are ordinary documents: a draft people can read, edit and approve, or
a file that is read, searched and cited like an upload. Never a side store.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from fastapi import HTTPException, status

from api.addon.context import READ, UPLOAD, Context
from api.core.limits import assert_can_create_doc
from api.core.utils import add_document_bytes
from api.ingestion import SUPPORTED_EXTENSIONS, place_label
from api.services import draft_files

logger = logging.getLogger(__name__)

MAX_TEXT_BYTES = 200 * 1024
MAX_FILE_BYTES = 100 * 1024 * 1024  # the upload limit for documents (routes/files.py)


async def save_draft(ctx: Context, workspace_id: int, *, title: str, content: str, made_by: str,
                     request: Optional[str] = None, sources: Optional[List[Dict[str, Any]]] = None,
                     files: Optional[Dict[str, Union[bytes, Path]]] = None) -> int:
    """Save Markdown as a draft in the workspace, and return its id.

    made_by    the add-on or tool, so people can see where a draft came from
    request    what the person asked for, shown with the draft; defaults to
               "Made by <made_by>"
    sources    the passages it was written from, as addon.search returns
               them, so a reader can check it
    files      bytes, or a Path to them, by name with its ending ("p7-1.png"). The
               text shows one on a line of its own: ![What it is](picture:p7-1), or
               video: (.mp4), audio: (.m4a), or [Subtitles](file:subtitles.srt)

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
    if files:
        await asyncio.to_thread(draft_files.save, int(workspace_id), int(draft["id"]), files)
    await _record(ctx, "draft", int(draft["id"]))
    await _announce_draft(ctx, int(workspace_id), int(draft["id"]))
    return int(draft["id"])


async def read_draft(ctx: Context, draft_id: int, name: Optional[str] = None) -> Any:
    """A draft: {"id", "title", "content", "workspace_id"}. With name, that file of it, or None."""
    draft = await ctx.store.draft_repo.get(int(draft_id))
    if not draft or not await ctx.can(READ, draft["workspace_id"]):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Draft not found")
    if name:
        return await asyncio.to_thread(draft_files.read, draft, name)
    return {key: draft[key] for key in ("id", "title", "content", "workspace_id")}


async def change_draft(ctx: Context, draft_id: int, *, content: str,
                       files: Optional[Dict[str, Union[bytes, Path]]] = None) -> None:
    """Put new text, and new files of the same names, in a draft that is there."""
    draft = await read_draft(ctx, draft_id)
    await ctx.require(UPLOAD, draft["workspace_id"])
    if files:
        await asyncio.to_thread(draft_files.save, draft["workspace_id"], draft["id"], files)
    if not await ctx.store.draft_repo.update(draft["id"], title=None, content=content):
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Could not change the draft")
    await _announce_draft(ctx, draft["workspace_id"], draft["id"])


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


async def save_text(ctx: Context, *, title: str = "", text: str = "",
                    passages: Optional[List[Dict[str, Any]]] = None,
                    sources: Optional[List[Dict[str, Any]]] = None,
                    tables: Optional[List[Dict[str, Any]]] = None, private: bool = False) -> None:
    """Answer with text on the screen, with its sources, and save no document.

    text       Markdown, such as a chat answer
    passages   quoted sentences, each with its own source: {"text", "file_id",
               "file_name", "page"}
    sources    the documents the text was written from: {"file_id", "file_name", "page"}
    tables     a look at some rows: {"name", "headers", "rows", "row_count"}
    private    only the person who ran it sees the text, as with a conversation

    Only inside a job: the text is kept on the run, for everyone who may read
    the workspace, and goes when the run does.
    """
    record = getattr(ctx, "record_text", None)
    if record is None:
        raise ValueError("save_text() works inside a job")
    if not ((text or "").strip() or passages or tables):
        raise ValueError("save_text() needs text, passages or tables")
    def placed(items):
        return [{"place": place_label(i.get("file_name") or "", i.get("page")), **i} for i in items or []]
    answer = {"title": (title or "")[:200], "text": text or "", "passages": placed(passages),
              "sources": placed(sources), "tables": tables or [], "private": private}
    if len(json.dumps(answer, default=str).encode("utf-8")) > MAX_TEXT_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail="That result is too long to show. Save it as a document instead.")
    await record(answer)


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


# "$1,234.56", "-$62.65", "€15.00", "1234.5". Only a dot for decimals and
# commas between thousands: "1.234,56" stays text rather than risk reading
# twelve hundred as one point two.
_MONEY = re.compile(r"^(-)?[$€£¥₦]?(-)?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?$")


def _cell(value: Any) -> Tuple[Any, Optional[str]]:
    """(value, number format) for one cell. Numbers and amounts become numbers,
    so an accountant can add up a column; codes with a leading zero ("00123")
    and long digit runs (card, account numbers) stay text, or Excel would drop
    the zeros or round them."""
    if not isinstance(value, str):
        return value, None
    v = value.strip().replace(" ", "") if value.strip() else ""
    found = _MONEY.match(v)
    if not found:
        return value, None
    sign = -1 if (found.group(1) or found.group(2)) else 1
    whole, decimals = found.group(3).replace(",", ""), found.group(4) or ""
    if (len(whole) > 1 and whole[0] == "0") or len(whole) > 12:
        return value, None
    if decimals:
        return sign * float(whole + decimals), "#,##0.00"
    return sign * int(whole), ("#,##0" if "," in found.group(3) else None)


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
            cells = [_cell(v) for v in row]
            ws.append([value for value, _ in cells])
            for column, (_, fmt) in enumerate(cells, start=1):
                if fmt:
                    ws.cell(row=ws.max_row, column=column).number_format = fmt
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
