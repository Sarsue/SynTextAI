"""Ingestion: one of Syntext's five modules (see api/language/__init__.py).

Reads an uploaded file into pages and passages, embeds them and stores them.

    SUPPORTED_EXTENSIONS            what a reader exists for
    reader_for(store, filename)     the processor for a file, or None
    processor.process(...)          read, chunk, embed, store

Readers:
    docling_processor.py   PDF (with OCR for scans), Word, Markdown, text
    spreadsheet.py         Excel (.xlsx) and CSV, row by row with headers

workflows/tasks.py runs a reader for each upload, then detects the document's
language (file_repo.detect_and_store_language), whatever the reader was.
"""
from typing import Any

# Kept in step with factory.py; here so asking what is supported does not load
# Docling and its models.
SUPPORTED_EXTENSIONS = ("pdf", "docx", "md", "txt", "xlsx", "csv")


def reader_for(store: Any, filename: str):
    """The processor for `filename`, or None when no reader exists."""
    from api.ingestion.factory import FileProcessingFactory
    return FileProcessingFactory(store).get_processor(filename)


__all__ = ["SUPPORTED_EXTENSIONS", "reader_for"]
