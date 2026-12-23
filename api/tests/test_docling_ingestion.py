"""What Docling must keep from a Word or text document on the way in.

These are the properties our own readers were fixed for before 2026-11-23,
asserted against Docling now that it does the reading. They are about what a
customer searches for and what a model is handed, not about how many chunks
come out.

1. Punctuation survives. Our old cleaner once turned billing@acme.com into
   billingacme.com and 555-0134 into 5550134 before embedding.
2. A table is a table: a Markdown header row, and no row cut in half, in every
   chunk that carries part of it.
"""
import json
import io

import pytest
from docx import Document  # installed with Docling, which reads DOCX through it

from api.ingestion.docling_processor import read_document

SECTION = """# Refund Policy

Customers may request a refund within 30 days, provided the item is unused.
Fees are non-refundable (see Schedule A).
Contact billing@acme.com or call 555-0134.
Late payments accrue 1.5% interest per month; balances above $1,200/month are escalated.
"""

HEADER = ["Plan", "Users", "Monthly", "Annual"]


def _price_docx(rows: int) -> bytes:
    doc = Document()
    doc.add_heading("Pricing", level=1)
    table = doc.add_table(rows=rows + 1, cols=4)
    for c, h in enumerate(HEADER):
        table.cell(0, c).text = h
    for r in range(1, rows + 1):
        for c, v in enumerate([f"Tier {r}", str(5 * r), f"${49 * r}", f"${470 * r}"]):
            table.cell(r, c).text = v
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize(
    "fragment",
    ["billing@acme.com", "555-0134", "1.5%", "$1,200/month", "(see Schedule A)"],
)
@pytest.mark.parametrize("filename", ["policy.txt", "policy.md"])
def test_punctuation_reaches_the_chunk(filename, fragment):
    units = read_document(SECTION.encode(), filename)["units"]
    assert fragment in " ".join(u["text"] for u in units)


def test_a_word_table_keeps_its_header_in_every_piece():
    units = read_document(_price_docx(120), "pricing.docx")["units"]
    pieces = [u["text"] for u in units if "Tier" in u["text"]]
    assert len(pieces) > 1, "the fixture must be big enough to split, or this proves nothing"
    for content in pieces:
        assert "Plan" in content and "Annual" in content, "a piece lost its column names"
        for line in content.splitlines():
            if line.strip().startswith("|"):
                assert line.count("|") == 5, f"a row was cut: {line!r}"


def test_a_document_without_pages_is_cited_by_section():
    read = read_document((SECTION + "\n# Shipping\n\nShips in 3 days.\n").encode(), "p.md")
    assert not read["paged"]
    assert sorted({u["page_num"] for u in read["units"]}) == [1, 2]


# A table Docling kept as one cell, because TableFormer could not finish its
# structure in 1,024 steps (the ViDoRe HR statistical annex: 69 to 76 rows a
# country), gets its rows and columns back from the PDF's word positions.

def _pdf(rows, xs, top=700, step=14):
    import typst

    # Each word at its own place, by its baseline, on a US Letter page.
    page = """#set page(width: 612pt, height: 792pt, margin: 0pt)
#set text(size: 9pt, top-edge: "baseline", bottom-edge: "baseline")
#for w in json(bytes(sys.inputs.words)) { place(top + left, dx: w.at(0) * 1pt, dy: w.at(1) * 1pt, w.at(2)) }"""
    words = [[x, 792 - (top - i * step), text]
             for i, row in enumerate(rows) for x, text in zip(xs, row) if text]
    return typst.compile(page.encode(), sys_inputs={"words": json.dumps(words)})


def _one_cell_table(text):
    from docling_core.types.doc import (BoundingBox, CoordOrigin, DoclingDocument, ProvenanceItem, Size,
                                        TableCell, TableData)

    doc = DoclingDocument(name="annex")
    doc.add_page(page_no=1, size=Size(width=612, height=792))
    cell = TableCell(text=text, start_row_offset_idx=0, end_row_offset_idx=1,
                     start_col_offset_idx=0, end_col_offset_idx=1)
    box = BoundingBox(l=40, t=760, r=580, b=300, coord_origin=CoordOrigin.BOTTOMLEFT)
    doc.add_table(data=TableData(num_rows=1, num_cols=1, table_cells=[cell]),
                  prov=ProvenanceItem(page_no=1, bbox=box, charspan=(0, len(text))))
    return doc


ANNEX = [
    ("Romania", "2019", "2020", "2021"),
    ("Population (1000 pers.)", "19414", "19328", "19202"),
    ("Employment rate (% 15-64)", "65.8", "65.6", "61.9"),
    ("Young (15-24)", "20.4", "19.3", "19.1"),
    ("Older (55-64)", "47.9", "48.5", "44.4"),
]


def test_a_table_kept_as_one_cell_gets_its_rows_and_columns_back():
    from api.ingestion.docling_processor import _rebuild_discarded_tables

    doc = _one_cell_table(" ".join(" ".join(r) for r in ANNEX))
    assert _rebuild_discarded_tables(doc, _pdf(ANNEX, (50, 250, 330, 410))) == 1

    table = doc.tables[0]
    assert (table.data.num_rows, table.data.num_cols) == (5, 4)
    grid = [[c.text for c in row] for row in table.data.grid]
    assert grid[0] == ["Romania", "2019", "2020", "2021"]
    assert grid[3] == ["Young (15-24)", "20.4", "19.3", "19.1"]
    assert all(c.column_header for c in table.data.grid[0])


def test_columns_too_close_to_tell_apart_stay_one_cell():
    """Numbers from two columns in one cell would pair a value with the wrong year."""
    from api.ingestion.docling_processor import _rebuild_discarded_tables

    rows = [("", "BE", "BG", "CZ"), ("BE", "3 325", "3 298", "2 843"), ("BG", "18 636", "11 159", "8 519"),
            ("CZ", "12 966", "10 540", "7 202")]
    doc = _one_cell_table(" ".join(" ".join(r) for r in rows))
    assert _rebuild_discarded_tables(doc, _pdf(rows, (50, 80, 104, 128))) == 0
    assert doc.tables[0].data.num_cols == 1


def test_a_grid_with_no_values_stays_one_cell():
    """Coloured squares with labels: a grid of empty cells says less than the text."""
    from api.ingestion.docling_processor import _rebuild_discarded_tables

    rows = [("", "AT", "BE", "BG"), ("D1", "", "", ""), ("D2", "", "", ""), ("D3", "", "", "")]
    doc = _one_cell_table("AT BE BG D1 D2 D3")
    assert _rebuild_discarded_tables(doc, _pdf(rows, (50, 250, 330, 410))) == 0
