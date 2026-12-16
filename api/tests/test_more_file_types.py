"""PowerPoint, pictures, web pages and emails (2026-12-14).

Docling, already our reader, read all of them; we only let PDF, Word, Markdown
and text through. What must survive: a slide keeps its number, a chart its
figures, the presenter's notes are searchable, a photo is read the right way up,
and a web page brings neither its scripts nor anything fetched from elsewhere.
"""
import io

import pytest
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

from api.ingestion import place_label
from api.ingestion.docling_processor import read_document


def _deck() -> bytes:
    deck = Presentation()
    first = deck.slides.add_slide(deck.slide_layouts[1])
    first.shapes.title.text = "Third quarter"
    first.placeholders[1].text = "Revenue grew 12%"
    first.notes_slide.notes_text_frame.text = "The Lagos office opened in August."
    second = deck.slides.add_slide(deck.slide_layouts[5])
    second.shapes.title.text = "Sales by region"
    data = CategoryChartData()
    data.categories = ["East", "West"]
    data.add_series("2025", (19.2, 21.4))
    second.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(2), Inches(5), Inches(3), data)
    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


def test_a_deck_is_cited_by_slide_with_its_chart_and_notes():
    read = read_document(_deck(), "q3.pptx")
    by_slide = {}
    for u in read["units"]:
        by_slide[u["page_num"]] = by_slide.get(u["page_num"], "") + "\n" + u["text"]
    assert "Revenue grew 12%" in by_slide[1]
    assert "Third quarter" in by_slide[1] and "Lagos office" in by_slide[1]
    assert "East" in by_slide[2] and "21.4" in by_slide[2], "a chart's numbers are its content"
    assert "Lagos" in next(u["page_text"] for u in read["units"] if u["page_num"] == 1)
    assert place_label("q3.pptx", 2) == "slide 2"


LINES = ["Invoice 20418", "Delivery on 14 March", "Compressor model ZX-9", "Total due 4,200 dollars"]


def _photo(orientation: int = 1, mode: str = "RGB") -> bytes:
    """A picture of text; orientation 6 is a phone held upright, stored sideways."""
    image = Image.new(mode, (1400, 1000), (0, 0, 0, 0) if mode == "RGBA" else "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=64)
    for i, line in enumerate(LINES):
        draw.text((90, 120 + i * 180), line, fill="black", font=font)
    out = io.BytesIO()
    if orientation == 6:
        image = image.rotate(90, expand=True)
        exif = Image.Exif()
        exif[0x0112] = 6
        image.save(out, "JPEG", exif=exif)
    else:
        image.save(out, "PNG")
    return out.getvalue()


@pytest.mark.ocr
@pytest.mark.parametrize("name,data", [
    ("shot.png", _photo()),
    ("sideways.jpg", _photo(orientation=6)),
    ("clear-background.png", _photo(mode="RGBA")),
])
def test_a_picture_of_text_is_read(name, data):
    text = " ".join(u["text"] for u in read_document(data, name)["units"])
    for wanted in ("20418", "14 March", "4,200"):
        assert wanted in text, f"{wanted!r} missing from {text!r}"


def test_a_web_page_brings_its_words_and_nothing_else():
    page = (b"<html><head><title>T</title><script>steal()</script></head><body><h1>Leave policy</h1>"
            b"<p>Staff get 25 days.</p><img src='http://169.254.169.254/latest'></body></html>")
    text = " ".join(u["text"] for u in read_document(page, "policy.html")["units"])
    assert "25 days" in text and "steal" not in text and "169.254" not in text


def test_an_email_keeps_who_when_and_what():
    mail = (b"From: Ann <ann@example.com>\r\nTo: bo@example.com\r\nSubject: Quote 118\r\n"
            b"Date: Mon, 1 Dec 2026 10:00:00 +0000\r\nMIME-Version: 1.0\r\n"
            b"Content-Type: text/plain; charset=utf-8\r\n\r\nThe quote is $4,200.\r\n")
    text = " ".join(u["text"] for u in read_document(mail, "quote.eml")["units"])
    for wanted in ("Quote 118", "ann@example.com", "2026-12-01", "$4,200"):
        assert wanted in text
    assert place_label("quote.eml", 1) is None
