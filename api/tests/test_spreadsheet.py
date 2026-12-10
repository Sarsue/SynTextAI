"""api/ingestion/spreadsheet.py: Excel and CSV read row by row with headers.

A number in a spreadsheet only means something next to its column header and
its row. These check each passage carries both, a citation's page is the
sheet, formulas come back as values, and the reader opens a table.
"""
import io

import pytest

from api.ingestion import SUPPORTED_EXTENSIONS
from api.ingestion.factory import SUPPORTED_EXTENSIONS as FACTORY_EXTENSIONS
from api.ingestion.spreadsheet import CHUNK_CHARS, read_spreadsheet


def _xlsx(sheets):
    import openpyxl
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        ws = book.create_sheet(name)
        for row in rows:
            ws.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_each_row_is_written_with_its_headers_and_sheet():
    data = _xlsx({
        "Summary": [["Note"], ["Leave balances by person"]],
        "Payroll": [["Name", "Days left", "Start"], ["Maria", 12, None], ["Chen", 3.0, "2024-01-02"]],
    })
    units = read_spreadsheet(data, "leave.xlsx")
    payroll = [u for u in units if u["page_num"] == 2]
    assert payroll, "the second sheet should be page 2"
    text = payroll[0]["text"]
    assert text.startswith("Sheet: Payroll\nColumns: Name, Days left, Start")
    assert "Row 2: Name: Maria; Days left: 12" in text
    # A whole-number float reads as Excel shows it, and empty cells are left out.
    assert "Row 3: Name: Chen; Days left: 3; Start: 2024-01-02" in text
    assert "| 2 | Maria | 12 |" in payroll[0]["page_text"]


def test_a_formula_is_read_as_its_saved_value():
    import openpyxl
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "Totals"
    ws.append(["Item", "Cost"])
    ws.append(["Total", "=1+1"])
    out = io.BytesIO()
    book.save(out)
    # openpyxl does not calculate, so a file it wrote holds no saved value:
    # the cell is empty rather than the formula text.
    text = read_spreadsheet(out.getvalue(), "t.xlsx")[0]["text"]
    assert "=1+1" not in text


def test_a_long_sheet_is_cut_into_chunks_that_each_say_where_they_are():
    rows = [["Invoice", "Amount"]] + [[f"INV-{i:05d}", i * 10] for i in range(400)]
    units = read_spreadsheet(_xlsx({"Invoices": rows}), "inv.xlsx")
    assert len(units) > 1
    for u in units:
        assert u["text"].startswith("Sheet: Invoices\nColumns: Invoice, Amount")
        assert len(u["text"]) <= CHUNK_CHARS + 100
    assert "Row 401: Invoice: INV-00399; Amount: 3990" in units[-1]["text"]


def test_a_csv_is_one_sheet_named_after_the_file():
    data = "Name;Days left\nMaria;12\n".encode("utf-8-sig")
    units = read_spreadsheet(data, "leave balances.csv")
    assert units[0]["page_num"] == 1
    assert units[0]["text"].startswith("Sheet: leave balances\nColumns: Name, Days left")
    assert "Row 2: Name: Maria; Days left: 12" in units[0]["text"]


def test_a_windows_csv_still_reads():
    data = "Nom,Ville\nRené,Montréal\n".encode("cp1252")
    assert "René" in read_spreadsheet(data, "x.csv")[0]["text"]


def test_an_empty_sheet_gives_nothing():
    assert read_spreadsheet(_xlsx({"Blank": []}), "b.xlsx") == []


def test_the_supported_lists_agree():
    assert tuple(SUPPORTED_EXTENSIONS) == tuple(FACTORY_EXTENSIONS)
    assert {"xlsx", "csv"} <= set(SUPPORTED_EXTENSIONS)


def test_a_citation_into_a_workbook_names_the_sheet():
    from api.ingestion import place_label
    assert place_label("leave.xlsx", 2) == "sheet 2"
    assert place_label("Report.PDF", 3) == "page 3"
    assert place_label("invoices.csv", 1) is None  # one sheet, nothing to name
    assert place_label("notes.md", None) is None
