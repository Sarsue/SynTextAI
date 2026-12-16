"""Which OCR reader a PDF's page images go to (docling_processor._ocr_route).

Scans are drawn here as image-only PDFs, so the route comes from a first
reading's language or, when that is unclear, from comparing the readers. The
measured case for each route is in the engineering overview.
"""
import io
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from api.ingestion import docling_processor as dp

FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")

TEXT = {
    "en": "You must keep your employment tax records for at least four years after "
          "the tax becomes due or is paid, whichever is later, and make them available.",
    "ru": "Налогоплательщики имеют право знать, что им необходимо делать для выполнения "
          "законов о налогообложении. Они имеют право на ясное объяснение законов.",
    "vi": "Người nộp thuế có quyền biết những gì họ cần làm để tuân thủ luật thuế. Họ có "
          "quyền nhận được những lời giải thích rõ ràng về luật thuế và các thủ tục.",
}


def scan(text: str) -> bytes:
    """A one-page image-only PDF of these words, 200 dpi, wrapped to the page."""
    if not FONT.exists():
        pytest.skip("DejaVu font not installed here")
    font = ImageFont.truetype(str(FONT), 34)
    img = Image.new("RGB", (1700, 2200), "white")
    draw = ImageDraw.Draw(img)
    words, line, y = (text + " ") * 6, "", 150
    for w in words.split():
        trial = (line + " " + w).strip()
        if draw.textlength(trial, font=font) > 1450:
            draw.text((120, y), line, fill="black", font=font)
            line, y = w, y + 52
        else:
            line = trial
    draw.text((120, y), line, fill="black", font=font)
    out = io.BytesIO()
    img.save(out, "PDF", resolution=200)
    return out.getvalue()


@pytest.mark.ocr
def test_an_english_scan_goes_to_the_default_reader():
    route, why = dp._ocr_route(scan(TEXT["en"]))
    assert route == "rapidocr:default", why


@pytest.mark.ocr
def test_a_russian_scan_goes_to_the_cyrillic_reader():
    route, why = dp._ocr_route(scan(TEXT["ru"]))
    assert route == "rapidocr:cyrillic", why


@pytest.mark.ocr
def test_a_vietnamese_scan_goes_to_tesseract_vietnamese():
    # Latin script, like English: only a first reading can tell them apart.
    route, why = dp._ocr_route(scan(TEXT["vi"]))
    assert route == "tesseract:vie", why


def test_ocr_options_for_each_kind_of_route():
    assert dp._ocr_options("tesseract:vie").lang == ["vie"]
    assert dp._ocr_options("rapidocr:default").lang == ["ch"]
    assert dp._ocr_options("rapidocr:cyrillic").lang == ["cyrillic"]


def test_a_korean_scan_goes_to_the_korean_reader():
    # Hangul: the default reader cannot read it, so the comparison decides.
    if not Path("/usr/share/fonts/truetype/noto").exists() and not list(Path("/usr/share/fonts").rglob("*CJK*")):
        pytest.skip("no Hangul font to draw a Korean scan with")
    route, why = dp._ocr_route(scan("납세자는 세법을 준수하기 위해 무엇을 해야 하는지 알 권리가 있습니다."))
    assert route == "rapidocr:korean", why


def sign(*lines: str) -> bytes:
    """A sign: a few words, too little to name a language from."""
    if not FONT.exists():
        pytest.skip("DejaVu font not installed here")
    img = Image.new("RGB", (1400, 900), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        draw.text((100, 110 + 140 * i), line, fill="black", font=ImageFont.truetype(str(FONT), 60))
    out = io.BytesIO()
    img.save(out, "PNG")
    return dp._image_as_pdf(out.getvalue())


@pytest.mark.ocr
@pytest.mark.parametrize("lines, reader", [
    (("CHEMICAL STORE", "Keep below 25 C", "Emergency shower: corridor B", "Contact: ext. 4471"), "default"),
    (("ВЫХОД", "Не загораживать"), "cyrillic"),
    (("ΕΞΟΔΟΣ ΚΙΝΔΥΝΟΥ", "Μην εμποδίζετε"), "el"),
])
def test_a_sign_goes_to_the_reader_surest_of_its_words(lines, reader):
    route, why = dp._ocr_route(sign(*lines))
    assert route == f"rapidocr:{reader}", why


@pytest.mark.ocr
def test_comparing_readers_leaves_the_shared_one_working():
    """RapidOCR keeps use_det and use_rec from the last call made on it."""
    import numpy as np

    dp._ocr_route(sign("NO ENTRY"))
    img = Image.new("RGB", (900, 300), "white")
    ImageDraw.Draw(img).text((60, 90), "FIRE EXIT", fill="black", font=ImageFont.truetype(str(FONT), 80))
    assert list(dp._ocr_engine()(np.array(img)).txts) == ["FIRE EXIT"]


def test_only_the_default_reader_turns_lines_over():
    assert dp._ocr_options("rapidocr:default").use_cls
    assert not dp._ocr_options("rapidocr:devanagari").use_cls


@pytest.mark.parametrize("text, route", [
    ("مخرج الطوارئ لا تسد الطريق", "tesseract:ara"),
    ("لطفا پیش از ورود گزارش دهید", "tesseract:fas"),
    ("ہنگامی راستہ بند نہ کریں", "tesseract:urd"),
])
def test_arabic_script_goes_to_the_pack_for_its_language(text, route):
    from api.language.languages import arabic_script_route

    assert arabic_script_route(text) == route


@pytest.mark.ocr
def test_one_word_on_a_photo_is_read():
    """Docling calls a sign a picture and drops its words."""
    img = Image.new("RGB", (1400, 900), "white")
    if not FONT.exists():
        pytest.skip("DejaVu font not installed here")
    ImageDraw.Draw(img).text((400, 380), "EXIT", fill="black", font=ImageFont.truetype(str(FONT), 120))
    out = io.BytesIO()
    img.save(out, "PNG")
    units = dp.read_document(out.getvalue(), "sign.png")["units"]
    assert [u["text"] for u in units] == ["EXIT"]
