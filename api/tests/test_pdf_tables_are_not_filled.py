"""A merged table cell is extracted once, not once per column it spans.

The Trane mini split error-code tables (HVAC Q1-Q5) came out of pymupdf4llm
with every code copied into all three columns, because PyMuPDF's
Table.to_markdown fills a spanned cell from its neighbour by default. The
processor turns that fill off (pdf_processor.py). This draws a real table with
a real merged cell and runs the real extractor, so a library upgrade that
starts passing its own fill_empty, or renames the method, fails here instead
of in a benchmark six weeks later.
"""
import fitz
import pymupdf4llm

import api.processors.pdf_processor  # noqa: F401  (applies the setting)


def _pdf_with_a_merged_cell() -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=400, height=300)
    left, right, top = 40, 360, 40
    xs = [left, 140, 250, right]
    ys = [top, 70, 100, 130]
    for y in ys:
        page.draw_line((left, y), (right, y))
    # Row 1 has its three cells; rows 2 and 3 are one cell spanning all three
    # columns, so only the outer verticals reach them.
    for x in xs:
        page.draw_line((x, ys[0]), (x, ys[1]))
    page.draw_line((left, ys[1]), (left, ys[3]))
    page.draw_line((right, ys[1]), (right, ys[3]))
    for x, label in zip(xs, ["Code", "Reason", "Remark"]):
        page.insert_text((x + 5, ys[0] + 20), label, fontsize=10)
    page.insert_text((left + 5, ys[1] + 20), "E7 ambient sensor failure", fontsize=10)
    page.insert_text((left + 5, ys[2] + 20), "E8 discharge sensor failure", fontsize=10)
    data = doc.tobytes()
    doc.close()
    return data


def test_a_spanning_cell_is_written_once():
    with fitz.open(stream=_pdf_with_a_merged_cell(), filetype="pdf") as doc:
        text = pymupdf4llm.to_markdown(doc, page_chunks=True)[0]["text"]
    assert "|" in text, "the fixture must be read as a table, or this proves nothing:\n" + text
    assert text.count("E7 ambient sensor failure") == 1, text
    assert text.count("E8 discharge sensor failure") == 1, text
