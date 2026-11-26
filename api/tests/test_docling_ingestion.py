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
import io

import pytest
from docx import Document  # installed with Docling, which reads DOCX through it

from api.processors.docling_processor import read_document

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
