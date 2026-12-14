"""The words printed in a figure page reach the index (docling_processor._figure_text).

Docling drops every word inside a region it calls a picture; Goodman GSZC7 p7,
a model-number chart, was stored as its heading alone. What must hold:

1. A code stays on the same line as its meaning ("C = 21"" beside "Cabinet
   Width"'s neighbours, not split word by word), because that pairing is the
   answer.
2. A figure page whose words Docling already kept is not stored a second time.
3. Pieces respect the chunk size and carry the page's heading.
4. The real engine runs, offline, on a drawn chart (models baked in the image).
"""
import io

from PIL import Image, ImageDraw, ImageFont

from api.ingestion.docling_processor import _figure_text, _ocr_lines, _split_lines


def _box(x, y, w=40, h=10):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def test_boxes_on_one_row_become_one_line_left_to_right():
    boxes = [_box(300, 101), _box(10, 100), _box(10, 130), _box(80, 99)]
    texts = ["21\"", "C", "D", "="]
    assert _ocr_lines(boxes, texts) == ["C  =  21\"", "D"]


def test_lines_pack_whole_into_pieces_under_the_limit():
    lines = ["one two three", "four five", "six seven eight nine", "ten"]
    words = lambda s: len(s.split())
    pieces = _split_lines(lines, words, 6)
    assert pieces == ["one two three\nfour five", "six seven eight nine\nten"]
    assert all(words(p) <= 6 for p in pieces)


class _Doc:
    def __init__(self, md):
        self.md = md

    def export_to_markdown(self, page_no, image_placeholder="<!-- image -->"):
        return self.md.replace("<!-- image -->", image_placeholder)


class _Chunker:
    class tokenizer:
        @staticmethod
        def count_tokens(s):
            return len(s.split())


CHART = [
    "Cabinet Width",
    "B = 17 inches",
    "C = 21 inches",
    "D = 24 inches",
    "Refrigerant Charge",
    "4 = R-410A",
    "Airflow Delivered",
    "12   1200 CFM",
    "16   1600 CFM",
    "20   2000 CFM",
    "Expansion Device",
    "F   Flowrater",
    "V   Inverter Tuned Expansion Valve",
]


def _chart_png() -> bytes:
    img = Image.new("RGB", (1100, 60 + 46 * len(CHART)), "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=28)
    for i, line in enumerate(CHART):
        draw.text((40, 30 + 46 * i), line, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def test_a_drawn_chart_is_read_with_each_code_beside_its_meaning():
    read = _figure_text(_Doc("## PRODUCT IDENTIFICATION\n\n<!-- image -->"), {7: _chart_png()}, _Chunker)
    assert 7 in read, "the chart's words were not added"
    lines = read[7]["lines"]
    assert any("C" in l and "21" in l and "17" not in l for l in lines)
    assert any("16" in l and "1600" in l and "1200" not in l for l in lines)
    assert any("Inverter" in l and "Flowrater" not in l for l in lines)
    assert all(c.startswith("PRODUCT IDENTIFICATION\n") for c in read[7]["chunks"])


def test_a_figure_page_docling_already_read_is_not_stored_twice():
    kept = "## Product\n\n" + "\n".join(CHART * 2)
    assert _figure_text(_Doc(kept), {7: _chart_png()}, _Chunker) == {}
