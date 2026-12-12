"""Excel (.xlsx) and CSV, read as tables rather than as text.

WHY NOT DOCLING

Docling can turn a workbook into text, but a spreadsheet's meaning is in its
grid: a number is only an answer next to its column header and its row. Flattened
into prose, "12" loses that it is Maria's remaining leave days. So each row is
written out with its headers, "Row 14: Name: Maria; Days left: 12", and a
citation names the sheet the row is on.

THE UNIT SHAPE

The same units read_document returns (docling_processor.py), so storage,
embedding and resuming are shared:

    page_num    the sheet's position in the workbook, from 1 (a CSV is sheet 1).
                A citation's "page" is the sheet.
    text        one chunk of rows, starting "Sheet: <name>" and the column
                headers, so every chunk says where it is.
    page_text   the whole sheet as a Markdown table, what the reader opens.

Formulas are read as their last saved values (data_only): the number a person
sees in Excel, not "=SUM(B2:B9)". A workbook saved by a program that does not
store values has empty formula cells, the same as it would show in a viewer
that does not calculate.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import logging
import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

from api.ingestion.base_processor import FileProcessor

logger = logging.getLogger(__name__)

# Characters of rows per chunk. Docling's chunks are 400 tokens of the
# embedding model's tokenizer; 1,200 characters stays under that even for
# scripts that take more tokens per character.
CHUNK_CHARS = 1200
# Rows read per sheet. A sheet past this is a database export, not a document;
# its first rows are read and the rest is logged as skipped.
MAX_ROWS = 20000


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, dt.datetime):
        return value.date().isoformat() if value.time() == dt.time() else value.isoformat(sep=" ")
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    return str(value).strip()


def _table(rows: List[Tuple[int, List[str]]], headers: List[str]) -> str:
    def line(cells: Iterable[str]) -> str:
        return "| " + " | ".join(c.replace("|", "\\|").replace("\n", " ") for c in cells) + " |"
    out = [line(["Row"] + headers), line(["---"] * (len(headers) + 1))]
    out += [line([str(n)] + cells + [""] * (len(headers) - len(cells))) for n, cells in rows]
    return "\n".join(out)


# How far down find_header looks for the row that names the columns.
HEADER_LOOK = 50


def _header_index(filled: List[List[str]]) -> int:
    """Which of the first rows names the columns.

    Bank and card exports put a title, the account holder and a totals block
    above the table (a 2025 card statement: column names on row 12). The
    column names are the first row nearly as wide as the widest row near the
    top, with something under it. A sheet whose first row is its header, the
    usual case, gets row 0.
    """
    top = filled[:HEADER_LOOK]
    width = lambda cells: sum(1 for c in cells if c)
    widest = max(width(c) for c in top)
    for i, cells in enumerate(top):
        if width(cells) >= max(2, 0.6 * widest) and i + 1 < len(filled) and width(filled[i + 1]) >= 2:
            return i
    return 0


def _sheet_table(name: str, raw: Iterable[Tuple[int, List[Any]]], find_header: bool = False):
    """(headers, [(row number, cells)], rows above the headers) for one sheet,
    or (None, [], 0) when empty.

    The first row with anything in it names the columns, or with find_header
    the row _header_index picks; empty rows are skipped; every row is padded to
    the widest. Shared by reading for search (_sheet_units) and by the add-on
    toolbox (documents.table, with find_header). Reading for search does not
    use find_header yet: that changes what answers see and is measured first.
    """
    found: List[Tuple[int, List[str]]] = []
    for number, values in raw:
        cells = [_cell(v) for v in values]
        while cells and not cells[-1]:
            cells.pop()
        if not any(cells):
            continue
        if len(found) > MAX_ROWS + HEADER_LOOK:
            logger.warning(f"Sheet {name!r}: more than {MAX_ROWS} rows; the rest are not read")
            break
        found.append((number, cells))
    if not found:
        return None, [], 0
    at = _header_index([c for _, c in found]) if find_header else 0
    headers = [c or f"Column {i + 1}" for i, c in enumerate(found[at][1])]
    rows = found[at + 1:][:MAX_ROWS]
    width = max([len(headers)] + [len(c) for _, c in rows])
    headers = headers + [f"Column {i + 1}" for i in range(len(headers), width)]
    return headers, rows, at


def _sheet_units(index: int, name: str, raw: Iterable[Tuple[int, List[Any]]]) -> List[Dict[str, Any]]:
    """Units for one sheet. `raw` yields (row number, cell values)."""
    headers, rows, _ = _sheet_table(name, raw)
    if headers is None:
        return []

    page_text = f"## Sheet: {name}\n\n" + _table(rows, headers)
    if not rows:
        # Headers only: still a sheet someone may ask about.
        return [{"page_num": index, "text": f"Sheet: {name}\nColumns: {', '.join(headers)}",
                 "page_text": page_text}]

    lead = f"Sheet: {name}\nColumns: {', '.join(headers)}\n"
    units: List[Dict[str, Any]] = []
    chunk: List[str] = []
    size = len(lead)
    for number, cells in rows:
        pairs = "; ".join(f"{h}: {c}" for h, c in zip(headers, cells) if c)
        line = f"Row {number}: {pairs}"
        if chunk and size + len(line) + 1 > CHUNK_CHARS:
            units.append({"page_num": index, "text": lead + "\n".join(chunk), "page_text": page_text})
            chunk, size = [], len(lead)
        chunk.append(line)
        size += len(line) + 1
    if chunk:
        units.append({"page_num": index, "text": lead + "\n".join(chunk), "page_text": page_text})
    return units


def read_xlsx(data: bytes) -> List[Dict[str, Any]]:
    units: List[Dict[str, Any]] = []
    for index, (title, raw) in enumerate(_xlsx_sheets(data), start=1):
        units += _sheet_units(index, title, ((n, r) for n, r in enumerate(raw, start=1)))
    return units


def read_csv(data: bytes, filename: str) -> List[Dict[str, Any]]:
    name = os.path.splitext(os.path.basename(filename))[0]
    return _sheet_units(1, name, ((n, r) for n, r in enumerate(_csv_rows(data), start=1)))


def _xlsx_sheets(data: bytes):
    """(title, rows) per sheet. Rows are read lazily: consume a sheet's rows
    before asking for the next sheet, while the workbook is still open."""
    import openpyxl

    book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        for sheet in book.worksheets:
            yield sheet.title, (list(v) for v in sheet.iter_rows(values_only=True))
    finally:
        book.close()


def _csv_rows(data: bytes) -> List[List[str]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return list(csv.reader(io.StringIO(text), dialect))


def read_tables(data: bytes, filename: str) -> List[Dict[str, Any]]:
    """Each sheet as {"name", "headers", "rows", "skipped"}: cells as text, empty
    sheets left out, rows padded to the headers, column names found below any
    title or totals block (skipped: how many rows above them were left out). Blocking; call it off the event loop."""
    if filename.lower().endswith(".csv"):
        sheets = iter([(os.path.splitext(os.path.basename(filename))[0], iter(_csv_rows(data)))])
    else:
        sheets = _xlsx_sheets(data)
    out = []
    for name, raw in sheets:
        headers, rows, skipped = _sheet_table(name, ((n, r) for n, r in enumerate(raw, start=1)), find_header=True)
        if headers is not None:
            out.append({"name": name, "headers": headers, "skipped": skipped,
                        "rows": [cells + [""] * (len(headers) - len(cells)) for _, cells in rows]})
    return out


def read_spreadsheet(data: bytes, filename: str) -> List[Dict[str, Any]]:
    """Units for a .xlsx or .csv file. Blocking; call it off the event loop."""
    if filename.lower().endswith(".csv"):
        return read_csv(data, filename)
    return read_xlsx(data)


class SpreadsheetProcessor(FileProcessor):
    """Excel workbooks and CSV files."""

    def __init__(self, store: Any):
        super().__init__()
        self.store = store

    async def process(self, file_data: bytes, file_id: int, user_id: int,
                      filename: str, **kwargs) -> Dict[str, Any]:
        import asyncio

        file_type = "csv" if filename.lower().endswith(".csv") else "xlsx"
        try:
            units = await asyncio.to_thread(read_spreadsheet, file_data, filename)
        except Exception as e:
            self._log_error(f"Could not read the spreadsheet {filename}", e)
            return self._failed(file_id, file_type, "This spreadsheet could not be read")
        if not units:
            return self._failed(file_id, file_type, "This spreadsheet has no rows")

        try:
            await self.store.file_repo.update_file_status(int(file_id), "embedding")
        except Exception:
            logger.debug("Non-fatal: could not update status to 'embedding'")

        result = await self.embed_and_store_pages(
            units, file_id=int(file_id), user_id=user_id, filename=filename, file_type=file_type,
        )
        if result["stored_chunks"] == 0 and result["skipped_pages"] == 0:
            try:
                await self.store.file_repo.update_file_status(int(file_id), "failed")
            except Exception:
                logger.debug("Non-fatal: could not update status to 'failed'")
            return self._failed(file_id, file_type, "No content could be extracted from this spreadsheet")
        return {
            "success": True,
            "file_id": file_id,
            "metadata": {
                "page_count": result["total_pages"],
                "chunk_count": result["stored_chunks"],
                "resumed_pages": result["skipped_pages"],
                "processor_type": "spreadsheet",
            },
        }

    @staticmethod
    def _failed(file_id, file_type: str, error: str) -> Dict[str, Any]:
        return {"success": False, "file_id": file_id, "error": error,
                "metadata": {"processor_type": "spreadsheet", "file_type": file_type}}
