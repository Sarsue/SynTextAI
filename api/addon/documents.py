"""Documents in a workspace, for add-ons: list them, read them, get the original.

Every call checks that the person may read the document's workspace, now.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List

from fastapi import HTTPException, status
from sqlalchemy import text

from api.addon.context import READ, Context, not_found
from api.core.utils import download_document, saved_reading
from api.ingestion.media import MEDIA_EXTENSIONS

# The most an add-on can pull into memory in one call. Recordings can be
# gigabytes; an add-on that needs one whole should say so in its label and
# work from the transcript where it can.
MAX_ORIGINAL_BYTES = 100 * 1024 * 1024


async def _file(ctx: Context, file_id: int) -> Dict[str, Any]:
    """The file record, if this person may read it. Otherwise 404, never 403,
    so an add-on cannot be used to learn which ids exist elsewhere."""
    record = await ctx.store.file_repo.get_file_by_id(int(file_id))
    if not record or record.get("workspace_id") is None:
        raise not_found()
    if not await ctx.can(READ, record["workspace_id"]):
        raise not_found()
    return record


def _summary(record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": record["id"],
        "name": record["file_name"],
        "type": record.get("file_type"),
        "status": record.get("processing_status"),
        "language": record.get("language"),
        "workspace_id": record.get("workspace_id"),
        "replaced": record.get("superseded_by_id") is not None,
        "added": record.get("created_at"),
    }


async def in_workspace(ctx: Context, workspace_id: int, *, limit: int = 200) -> List[Dict[str, Any]]:
    """The workspace's documents, newest first: id, name, type, status, language."""
    await ctx.require(READ, workspace_id)
    found = await ctx.store.file_repo.get_files_for_user(
        ctx.user_id, skip=0, limit=max(1, min(int(limit), 1000)), workspace_id=int(workspace_id),
    )
    return [_summary(item) for item in (found or {}).get("items", [])]


async def get(ctx: Context, file_id: int) -> Dict[str, Any]:
    """One document's summary."""
    return _summary(await _file(ctx, file_id))


async def pages(ctx: Context, file_id: int) -> List[Dict[str, Any]]:
    """The document page by page, as Syntext read it: [{"page": 1, "text": "..."}].

    A spreadsheet's page is a sheet; a recording's page is a minute (see
    transcript() for exact timings).
    """
    await _file(ctx, file_id)
    rows = await ctx.store.file_repo.get_file_pages(int(file_id))
    return [{"page": r["page_number"], "text": r["content"]} for r in rows]


PICTURE_DPI = 220
LEAST_PICTURE = (90, 45)        # points, wide and high: under this it is a logo or an icon


async def pictures(ctx: Context, file_id: int, first: int = 1, last: int | None = None) -> List[Dict[str, Any]]:
    """The pictures in a PDF or an uploaded photo, in order: [{"page", "png", "reader"}].

    A diagram drawn with lines counts as one, wherever it is on the page. reader is
    for addon.translation: which of Syntext's readers knows the document's script.
    Other kinds of document have none yet, nor has a PDF read before 2026-12-23, when
    Syntext began to keep where its pictures are: add it again.
    """
    from api.ingestion.docling_processor import IMAGE_EXTENSIONS, READER_VERSION

    record = await _file(ctx, file_id)
    kind = (record["file_name"] or "").rsplit(".", 1)[-1].lower()
    if kind != "pdf" and kind not in IMAGE_EXTENSIONS:
        return []
    reading = (await saved_reading(record, READER_VERSION) or {}).get("document") or {}
    if kind == "pdf" and not reading.get("pictures"):
        return []
    data = await original(ctx, file_id)
    return await asyncio.to_thread(_cut_pictures, data, kind, reading, first, last)


def _cut_pictures(data: bytes, kind: str, reading: Dict[str, Any], first: int, last: int | None) -> List[Dict[str, Any]]:
    import io

    import pypdfium2
    from PIL import Image, ImageOps

    from api.ingestion.docling_processor import DEFAULT_OCR_ROUTE, _ocr_route

    def png(image) -> bytes:
        out = io.BytesIO()
        image.convert("RGB").save(out, "PNG")
        return out.getvalue()

    if kind != "pdf":
        photo = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        photo.thumbnail((3000, 3000))
        return [{"page": 1, "png": png(photo), "reader": DEFAULT_OCR_ROUTE}] if first <= 1 else []

    places: Dict[int, List[List[float]]] = {}
    for item in reading.get("pictures") or []:
        for at in item.get("prov") or []:
            page, box = int(at["page_no"]), at["bbox"]
            high = reading["pages"][str(page)]["size"]["height"]
            low = str(box.get("coord_origin", "")).upper().startswith("BOTTOM")
            top, bottom = (high - box["t"], high - box["b"]) if low else (box["t"], box["b"])
            if first <= page and (last is None or page <= last):
                places.setdefault(page, []).append([box["l"], top, box["r"], bottom])
    if not places:
        return []
    route, _ = _ocr_route(data)
    out = []
    pdf = pypdfium2.PdfDocument(data)
    try:
        for page in sorted(places):
            sheet = pdf[page - 1]
            image = None
            for left, top, right, bottom in _joined(places[page]):
                if right - left < LEAST_PICTURE[0] or bottom - top < LEAST_PICTURE[1]:
                    continue
                image = image or sheet.render(scale=PICTURE_DPI / 72).to_pil()
                scale = PICTURE_DPI / 72
                # A little more than the reader marked, or a label at the edge is cut.
                out.append({"page": page, "reader": route, "png": png(image.crop((
                    max(0, int((left - 6) * scale)), max(0, int((top - 6) * scale)),
                    min(image.width, int((right + 6) * scale)), min(image.height, int((bottom + 6) * scale)))))})
    finally:
        pdf.close()
    return out


def _joined(boxes: List[List[float]], near: float = 12) -> List[List[float]]:
    """Boxes that touch, or nearly, are one picture the reader saw in parts."""
    done: List[List[float]] = []
    for box in sorted(boxes, key=lambda b: (b[1], b[0])):
        while True:
            other = next((d for d in done if box[0] < d[2] + near and d[0] < box[2] + near
                          and box[1] < d[3] + near and d[1] < box[3] + near), None)
            if other is None:
                break
            done.remove(other)
            box = [min(box[0], other[0]), min(box[1], other[1]), max(box[2], other[2]), max(box[3], other[3])]
        done.append(box)
    return sorted(done, key=lambda b: (b[1], b[0]))


async def transcript(ctx: Context, file_id: int) -> List[Dict[str, Any]]:
    """A recording's transcript: [{"start": 0.0, "end": 58.2, "text": "..."}], in seconds.

    Today Syntext keeps a transcript in one-minute passages, so each entry is a
    minute, not a sentence. Sentence timings come with the lecture clips work.
    """
    record = await _file(ctx, file_id)
    extension = (record["file_name"] or "").rsplit(".", 1)[-1].lower()
    if extension not in MEDIA_EXTENSIONS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That document is not a recording")
    async with ctx.store.file_repo.get_async_session() as session:
        rows = (await session.execute(
            text("SELECT page_number, content, meta_data FROM segments "
                 "WHERE file_id = :fid ORDER BY page_number NULLS LAST, id"),
            {"fid": int(file_id)},
        )).all()
    out = []
    for page, content, meta in rows:
        meta = meta or {}
        flags = meta.get("flags") if isinstance(meta.get("flags"), dict) else meta
        start = flags.get("start_time")
        end = flags.get("end_time")
        out.append({
            "start": float(start) if start is not None else float(((page or 1) - 1) * 60),
            "end": float(end) if end is not None else None,
            "text": content or "",
        })
    return out


async def original(ctx: Context, file_id: int) -> bytes:
    """The file exactly as it was uploaded."""
    record = await _file(ctx, file_id)
    data = await asyncio.to_thread(download_document, record.get("file_url") or "")
    if data is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="That file is missing from storage")
    if len(data) > MAX_ORIGINAL_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail="That file is too large to open in an add-on")
    return data


MAX_TABLE_ROWS = 20000  # the same cap reading for search uses (ingestion/spreadsheet.py)


async def table(ctx: Context, file_id: int) -> List[Dict[str, Any]]:
    """A .xlsx or .csv document as tables: [{"name", "headers", "rows"}], one per
    sheet, every cell as text. The same reading answers use, so a tool sees
    the same columns a person asks about."""
    import asyncio
    import os as _os

    from api.ingestion.spreadsheet import read_tables

    record = await _file(ctx, file_id)
    name = record.get("file_name") or ""
    if _os.path.splitext(name)[1].lower() not in (".xlsx", ".csv"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{name} is not a spreadsheet")
    data = await original(ctx, file_id)
    return await asyncio.to_thread(read_tables, data, name)

