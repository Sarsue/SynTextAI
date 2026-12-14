"""Ingestion: one of Syntext's five modules (see api/language/__init__.py).

Reads an uploaded file into pages and passages, embeds them and stores them.

    SUPPORTED_EXTENSIONS            what a reader exists for
    reader_for(store, filename)     the processor for a file, or None
    place_label(filename, page)     "page 3", "sheet 2", or None, for citations
    processor.process(...)          read, chunk, embed, store

Readers:
    docling_processor.py   PDF (with OCR for scans), Word, PowerPoint, web
                           pages, emails, pictures of text, Markdown, text
    spreadsheet.py         Excel (.xlsx) and CSV, row by row with headers
    media.py               audio and video, by the minute, via the speech service

workflows/tasks.py runs a reader for each upload, then detects the document's
language (file_repo.detect_and_store_language), whatever the reader was.
"""
from typing import Any

# Kept in step with factory.py; here so asking what is supported does not load
# Docling and its models.
SUPPORTED_EXTENSIONS = ("pdf", "docx", "pptx", "md", "txt", "html", "htm", "eml",
                        "png", "jpg", "jpeg", "webp", "tif", "tiff", "xlsx", "csv",
                        "mp3", "m4a", "wav", "mp4", "mov", "webm")


def reader_for(store: Any, filename: str):
    """The processor for `filename`, or None when no reader exists."""
    from api.ingestion.factory import FileProcessingFactory
    return FileProcessingFactory(store).get_processor(filename)


def place_label(filename: str, page: Any) -> str | None:
    """Where in a document a passage sits, in the reader's words, lowercase.

    A spreadsheet reader stores each sheet as a page (spreadsheet.py), so
    "page 2" of a workbook is its second sheet and says so. A recording's page
    is a minute (media.py): page 13 is "at 12:00". A CSV has one sheet
    and no place worth naming; nor has an email or a picture. A PowerPoint
    page is a slide. None when there is no page.
    """
    if page is None:
        return None
    ext = (filename or "").rsplit(".", 1)[-1].lower() if "." in (filename or "") else ""
    if ext in ("csv", "eml", "png", "jpg", "jpeg", "webp"):
        return None
    if ext == "pptx":
        return f"slide {page}"
    if ext == "xlsx":
        return f"sheet {page}"
    if ext in ("mp3", "m4a", "wav", "mp4", "mov", "webm"):
        # A recording's page is its minute (media.py); the citation itself
        # uses the second the speech starts, when it has it.
        from api.ingestion.media import clock
        return f"at {clock((int(page) - 1) * 60)}"
    return f"page {page}"


__all__ = ["SUPPORTED_EXTENSIONS", "reader_for", "place_label"]
