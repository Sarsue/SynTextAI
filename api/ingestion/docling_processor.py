"""
Every document is read by Docling (IBM, MIT licence) and cut by its
HybridChunker. Nothing in this file reads a PDF, a Word file or a table itself.

WHY (decided by Osas 2026-11-23)

Until this date ingestion was ~1,400 lines of our own: PyMuPDF and pymupdf4llm
with patched table rendering, a gate deciding which pages to send to a hosted
vision model, a cache of those paid reads, python-docx with a hand-built
Markdown table writer, and two hand-written chunkers. Each fix was measured and
each was real, but every one was a patch on a reader we owned. Docling does the
same jobs with trained models (layout, TableFormer for table structure, OCR),
runs offline at no per-page cost, and is maintained by people whose whole job
it is.

WHAT IS STILL OURS, AND WHY EACH PIECE IS

- The choice of options below. Each one is a Docling switch, not code.
- Tables are written into chunks as Markdown, not Docling's default
  "row, column = value" triplets: Markdown is what the answer agents and the
  reader already see, and every table measurement since 2026-08 was on it.
- The tokenizer is Qwen3-Embedding-0.6B's, because that is the model the chunk
  is embedded with. Counting with any other tokenizer makes the size limit a
  guess: a 400-token chunk by one count can be 300 or 500 by another.
- Chunks hang off the page they start on, because the page is the citation
  unit and retrieval joins every chunk to one page (see embed_and_store_pages).
- A page that is mostly figure is rendered to PNG and kept in GCS, so the
  reader can open the diagram itself (get_page_figure): a wiring diagram means
  what it means by where its lines go, and no text carries that.
- The words printed inside a figure page are read back by OCR (_figure_text):
  Docling drops every word in a region it calls a picture.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import subprocess
import threading
from importlib.metadata import version
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from docling.datamodel.base_models import DocumentStream, InputFormat
from docling.datamodel.pipeline_options import (
    PdfPipelineOptions,
    RapidOcrOptions,
    TableFormerMode,
    TesseractCliOcrOptions,
)
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.transforms.chunker.hierarchical_chunker import (
    ChunkingDocSerializer,
    ChunkingSerializerProvider,
)
from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from docling_core.transforms.serializer.markdown import MarkdownTableSerializer
from docling_core.types.doc import ContentLayer, DoclingDocument, PictureItem, TableCell, TableData
import pypdfium2  # Docling's own PDF dependency: counts pages, and the word boxes of _grid_from_words
from transformers import AutoTokenizer

from api.language.languages import (
    DEFAULT_OCR_ROUTE,
    SPECIALIST_READERS,
    arabic_script_route,
    detect_language,
    detect_language_scored,
    ocr_route,
)
from api.core.utils import save_reading, saved_reading, store_document_bytes
from api.ingestion import tableformer_cache
from api.ingestion.base_processor import FileProcessor
from api.repositories.repository_manager import RepositoryManager

logger = logging.getLogger(__name__)

# The embedding model's own tokenizer, so a chunk's size is counted the way the
# embedder will count it. Same model as MODEL_EMBEDDING_ID in production.
TOKENIZER_ID = os.getenv("CHUNK_TOKENIZER_ID", "Qwen/Qwen3-Embedding-0.6B")

# 400 is what the old splitter targeted and every benchmark since 2026-08-30
# was measured at; changing it is a separate, measured decision.
CHUNK_TOKENS = int(os.getenv("CHUNK_TOKENS", "400"))

# No figure descriptions. Docling can run SmolVLM-256M on each picture, and
# measured 2026-11-23 on CPU five Trane pages took 1,244s and 3.5GB with it
# (still over 500s at batch 1, scale 1) against ~30s without; its weights
# were 3.3GB of the image. A figure contributes the words printed in it, and
# its image is kept for the reader.

# A PDF is converted PAGE_WINDOW pages at a time and the pieces joined with
# DoclingDocument.concatenate. Measured 2026-11-23 on the 71-page Trane manual:
# one conversion of the whole file grew ~50MB a page and was killed at 4GB
# (twice, with and without OCR or picture images). Ten-page windows held at
# 2.6GB; five-page windows with batch size 1 at 1.9GB, at the same ~6s a page.
PAGE_WINDOW = int(os.getenv("DOCLING_PAGE_WINDOW", "5"))


class _MarkdownTables(ChunkingSerializerProvider):
    def get_serializer(self, doc: DoclingDocument):
        return ChunkingDocSerializer(doc=doc, table_serializer=MarkdownTableSerializer())


# Settings passed through to RapidOCR.
#
# Detection never sees an image larger than 2000px on its long side. RapidOCR's
# default only enlarges small images (limit_type "min", 736) and never shrinks
# large ones, so a full-page wiring diagram Docling hands it at 216 dpi was
# detected at full size: Goodman GVXC p85-99 peaked at 3.64GB, against 2.99GB
# with Tesseract, in a worker allowed 4GB. Capped at 2000: 3.07GB, the same
# 482,687 characters out, and the 22 test scans read as well or slightly
# better (0.937 vs 0.933 character F1 clean). Measured 2026-12-05.
#
# Not 2400 on the whole page, as exp5b used for Cyrillic outside Docling:
# inside Docling that was killed at 4GB.
RAPIDOCR_PARAMS: Dict[str, Any] = {"Det.limit_type": "max", "Det.limit_side_len": 2000}


def _ocr_options(route: str):
    """Docling's OCR settings for a route from language/languages.ocr_route.

    rapidocr:<code> is RapidOCR (Apache-2.0) on onnxruntime with PP-OCR's
    recognizer for <code>; "default" is PP-OCRv6's multilingual model (about
    fifty Latin-script languages, Chinese, Japanese). tesseract:<pack> is the
    Tesseract binary with that language pack installed in the image.

    use_cls turns over lines it thinks are upside down. It knows Latin and
    Chinese, and turned good Hindi and Thai lines on their heads: the share of
    a Hindi page read went from 0.07 to 1.00 without it, Thai 0.92 to 1.00
    (2026-12-14).
    """
    engine, _, name = route.partition(":")
    if engine == "tesseract":
        return TesseractCliOcrOptions(lang=[name])
    params: Dict[str, Any] = dict(RAPIDOCR_PARAMS)
    return RapidOcrOptions(
        lang=["ch" if name == "default" else name],
        backend="onnxruntime",
        rapidocr_params=params,
        use_cls=name == "default",
    )


def _converter(route: str = DEFAULT_OCR_ROUTE) -> DocumentConverter:
    # TableFormer's decoder redid all its earlier work at every step; this keeps
    # it. Identical tables, 1.5x to 11x faster on table pages (2026-12-06).
    tableformer_cache.apply()
    pdf = PdfPipelineOptions()
    pdf.do_ocr = True
    # Which OCR reads the page images is chosen per document (_ocr_route).
    # It was Tesseract with English only, whatever the document: measured
    # 2026-12-05 it read a scanned Chinese page at 0.21 of the characters and
    # a Russian one at 0.08.
    pdf.ocr_options = _ocr_options(route)
    pdf.do_table_structure = True
    # ACCURATE, Docling's default. FAST was tried 2026-11-23 to save memory and
    # scrambled the Trane error-code table and the Carrier charging chart (HVAC
    # Q5-8). ACCURATE reads both, but needs 2.7GB on Goodman GVXC p92, a wiring
    # diagram the layout model calls a table, so the worker gets 4GB.
    pdf.table_structure_options.mode = TableFormerMode.ACCURATE
    # Docling keeps no picture crops: every crop stays in memory until the
    # whole document is joined, and the 114-page Goodman GVXC manual (112
    # images) was OOM-killed at 3GB with them on (2026-11-23). Figure pages
    # are rendered one at a time afterwards instead (_figure_pages).
    pdf.generate_picture_images = False
    # One page in flight per stage: the memory measurement above. Larger
    # batches bought no speed on CPU.
    pdf.layout_batch_size = pdf.table_batch_size = pdf.ocr_batch_size = 1
    pdf.queue_max_size = 2
    return DocumentConverter(
        allowed_formats=[InputFormat.PDF, InputFormat.DOCX, InputFormat.MD, InputFormat.PPTX,
                         InputFormat.HTML, InputFormat.EMAIL],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pdf)},
    )


# Loading the models takes seconds and a few hundred MB, so it happens once
# per process. The lock is because the worker can run two ingests at once and
# Docling's pipelines are not documented as safe to build concurrently.
_lock = threading.Lock()
_shared: Dict[str, Any] = {}


def _tools(route: str = DEFAULT_OCR_ROUTE):
    """The converter for this OCR route, and the chunker.

    One converter is kept, for the last route used: each holds its own layout
    and table models (hundreds of MB), and the worker has 4GB. Nearly every
    document takes the default route, so a switch, which costs a few seconds
    of model loading, is rare. A conversion already running keeps the
    converter it started with.
    """
    with _lock:
        if _shared.get("route") != route:
            _shared["converter"] = _converter(route)
            _shared["route"] = route
        if "chunker" not in _shared:
            tokenizer = HuggingFaceTokenizer(
                tokenizer=AutoTokenizer.from_pretrained(TOKENIZER_ID),
                max_tokens=CHUNK_TOKENS,
            )
            _shared["chunker"] = HybridChunker(
                tokenizer=tokenizer, serializer_provider=_MarkdownTables()
            )
        return _shared["converter"], _shared["chunker"]


# A table whose structure TableFormer could not finish is rebuilt from the
# PDF's own word positions. TableFormer writes at most 1,024 structure tokens
# (its position table is that size, so the limit cannot be raised), and on a
# larger table Docling throws the structure away and keeps the text as one
# cell. Measured 2026-12-17 on ViDoRe HR: 25 tables in 14 reports, among them
# every country page of the statistical annex (69 to 76 rows). Cut into
# passages, "Young (15-24) 27.7 25.6 25.8" kept neither the country nor the
# years, and the writer declined a row of bare numbers with the right page in
# hand. With rows and columns back, the chunker repeats the header row in
# every passage of the table (HybridChunker.repeat_table_header).
#
# Words on one line within half a line height are a row; words closer than
# PHRASE_GAP line heights are one phrase ("Population (LFS, total)");
# columns are the gaps no phrase crosses, over the rows that have more than
# one phrase. A grid that is not at least 2 by 2, or loses words, is not used.
PHRASE_GAP = 1.6
# A value, as opposed to a label: "3 325", "-7.1 %", "0.2 pps", ":".
_NUMBER = re.compile(r"[-+\u2212]?[\d\s.,:%]+(?:pps|pp)?")


def _words_in(page, box) -> List[Tuple[float, float, float, float, str]]:
    """(left, bottom, right, top, text) of each word inside box, PDF points.

    Gaps are judged against the table's typical character height, not each
    character's own box: a "." or an "n" is short, and judged by itself
    "65.4" came out as "65 .4" and "Population" as "Populatio n". A "1" is
    narrower than the room it takes, so up to 0.6 of a height is one word.
    """
    tp = page.get_textpage()
    chars = []
    for i in range(tp.count_chars()):
        ch = tp.get_text_range(i, 1)
        l, b, r, t = tp.get_charbox(i)
        inside = box.l - 2 <= l and r <= box.r + 2 and box.b - 2 <= b and t <= box.t + 2
        chars.append((ch, l, b, r, t, inside))
    tall = sorted(t - b for ch, l, b, r, t, inside in chars if inside and ch.strip())
    if not tall:
        return []
    h = tall[len(tall) // 2] or 1.0
    words, cur = [], None
    for ch, l, b, r, t, inside in chars:
        if not ch.strip() or not inside or (cur and (l - cur[2] > 0.6 * h or abs((b + t) / 2 - cur[5]) > 0.5 * h)):
            if cur:
                words.append(tuple(cur[:5]))
            cur = None
            if not ch.strip() or not inside:
                continue
        if cur is None:
            cur = [l, b, r, t, ch, (b + t) / 2]
        else:
            cur[1:5] = [min(cur[1], b), r, max(cur[3], t), cur[4] + ch]
    if cur:
        words.append(tuple(cur[:5]))
    return words


def _grid_from_words(words) -> Optional[List[List[str]]]:
    """Rows of cells, or None when the words do not make a grid."""
    if not words:
        return None
    height = sorted(w[3] - w[1] for w in words)[len(words) // 2] or 1.0
    rows: List[List[Any]] = []
    for w in sorted(words, key=lambda w: (-(w[1] + w[3]) / 2, w[0])):
        mid = (w[1] + w[3]) / 2
        if rows and abs(rows[-1][0] - mid) < 0.5 * height:
            rows[-1][1].append(w)
        else:
            rows.append([mid, [w]])
    phrases: List[List[List[Any]]] = []
    for _, ws in rows:
        line: List[List[Any]] = []
        for w in sorted(ws, key=lambda w: w[0]):
            if line and w[0] - line[-1][1] < PHRASE_GAP * height:
                line[-1][1], line[-1][2] = w[2], line[-1][2] + " " + w[4]
            else:
                line.append([w[0], w[2], w[4]])
        phrases.append(line)
    # Columns: the x ranges covered by some phrase of a row with several.
    spans = sorted((p[0], p[1]) for line in phrases if len(line) > 1 for p in line)
    if not spans:
        return None
    cols = [list(spans[0])]
    for l, r in spans[1:]:
        if l <= cols[-1][1]:
            cols[-1][1] = max(cols[-1][1], r)
        else:
            cols.append([l, r])
    if len(rows) < 2 or len(cols) < 2:
        return None
    grid = [["" for _ in cols] for _ in phrases]
    collisions = filled = 0
    for i, line in enumerate(phrases):
        for l, r, text in line:
            mid = (l + r) / 2
            j = min(range(len(cols)), key=lambda k: 0 if cols[k][0] <= mid <= cols[k][1] else min(abs(mid - cols[k][0]), abs(mid - cols[k][1])))
            collisions += bool(_NUMBER.fullmatch(grid[i][j]) and _NUMBER.fullmatch(text))
            filled += 1
            grid[i][j] = (grid[i][j] + " " + text).strip()
    # Two numbers of one row in one cell: columns too close to tell apart
    # (posting_of_workers p39, 28 countries across with "3 325" style
    # numbers). A grid that pairs numbers with the wrong column misleads
    # where one cell of text only fails to help, so it is not used.
    if collisions > 0.02 * filled:
        return None
    # Most rows hold values. A grid of coloured squares (labour market p76:
    # deciles by country, marked by colour) has labels and nothing under
    # them, and is no better than the text.
    valued = sum(sum(bool(c) and bool(_NUMBER.fullmatch(c)) for c in row) >= 2 for row in grid[1:])
    if valued < 0.5 * (len(grid) - 1):
        return None
    return grid


def _rebuild_discarded_tables(doc: DoclingDocument, data: bytes) -> int:
    """Give tables Docling kept as one cell their rows and columns back."""
    pdf, rebuilt = None, 0
    for table in doc.tables:
        if table.data.num_rows > 1 or table.data.num_cols > 1 or not table.prov:
            continue
        prov = table.prov[0]
        try:
            pdf = pdf or pypdfium2.PdfDocument(data)
            page = pdf[prov.page_no - 1]
            words = _words_in(page, prov.bbox.to_bottom_left_origin(page.get_size()[1]))
            grid = _grid_from_words(words)
        except Exception:
            logger.exception(f"Rebuilding the table on page {prov.page_no} failed; it stays one cell")
            continue
        if grid is None:
            continue
        table.data = TableData(num_rows=len(grid), num_cols=len(grid[0]), table_cells=[
            TableCell(text=text, start_row_offset_idx=i, end_row_offset_idx=i + 1,
                      start_col_offset_idx=j, end_col_offset_idx=j + 1, column_header=i == 0)
            for i, row in enumerate(grid) for j, text in enumerate(row) if text
        ])
        # The text Docling kept under the table would be written out twice.
        kept = [c.resolve(doc) for c in table.children]
        if kept:
            doc.delete_items(node_items=kept)
        rebuilt += 1
    if pdf is not None:
        pdf.close()
    return rebuilt


def _first_page(chunk) -> Optional[int]:
    pages = [p.page_no for item in chunk.meta.doc_items for p in (item.prov or [])]
    return min(pages) if pages else None


# A page counts as a figure page when one picture covers this much of it. The
# same rule, and number, the old reader used to decide which pages were
# diagrams worth keeping as images (VISION_IMAGE_AREA, 2026-08-30).
FIGURE_AREA = float(os.getenv("FIGURE_AREA", "0.35"))
FIGURE_DPI = 150


def _figure_pages(doc: DoclingDocument, data: bytes, every: bool = False) -> Dict[int, bytes]:
    """PNG of every page that is mostly one picture, rendered one at a time.

    `every` is for an uploaded photo, where the page is the picture whatever
    the layout model made of it."""
    pages = set(range(1, len(doc.pages) + 1)) if every else set()
    for item, _ in doc.iterate_items():
        if not isinstance(item, PictureItem):
            continue
        for prov in item.prov or []:
            size = doc.pages.get(prov.page_no)
            if size and prov.bbox.area() >= FIGURE_AREA * size.size.width * size.size.height:
                pages.add(prov.page_no)
    if not pages:
        return {}
    out: Dict[int, bytes] = {}
    pdf = pypdfium2.PdfDocument(data)
    try:
        for n in sorted(pages):
            image = pdf[n - 1].render(scale=FIGURE_DPI / 72).to_pil()
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            out[n] = buf.getvalue()
    finally:
        pdf.close()
    return out


# OCR of a figure page's words.
#
# Docling calls a nomenclature chart, a spec sheet drawn as artwork or a
# labelled diagram a picture, and drops every word inside it. Goodman GSZC7 p7
# (two model-number charts) was stored as the heading "## PRODUCT
# IDENTIFICATION" and nothing else, though the answers to HVAC Q13/14/16 are
# printed on it as lists ("C = 21"", "4 = R-410A"); the top chart has no text
# layer at all, so only OCR can read it. Measured 2026-12-05: RapidOCR on the
# 150 dpi render, boxes grouped into lines, put all four facts on the right
# line in 4-8s on CPU, and indexing that text moved the HVAC retrieval check
# from 17/20 to 19/20 at 5. Local vision models on the same page either failed
# (qwen2.5vl:3b, minicpm-v, qwen3-vl:4b) or invented numbers (gemma3:4b wrote
# "29 = 2.1 Tons" for 2½), so plain OCR it is. onnxruntime, not RapidOCR's
# torch engine: same text, 3-4x faster on CPU (8s vs 34s on this page).
#
# Only when OCR finds much more than Docling kept, so a figure page whose words
# Docling did read is not stored twice. An uploaded photo has no such floor:
# a sign may say one word, and it is all there is to find.
FIGURE_OCR_MIN_WORDS = 20
FIGURE_OCR_RATIO = 2.0


def _rapidocr(model: Optional[Path] = None):
    """A RapidOCR reader: the default model, or a specialist recogniser."""
    from rapidocr import EngineType, RapidOCR

    onnx = EngineType.ONNXRUNTIME
    params: Dict[str, Any] = {
        "Det.engine_type": onnx, "Cls.engine_type": onnx, "Rec.engine_type": onnx}
    if model is not None:
        params["Rec.model_path"] = str(model)
    return RapidOCR(params=params)


def _ocr_engine():
    with _lock:
        if "ocr" not in _shared:
            _shared["ocr"] = _rapidocr()
        return _shared["ocr"]


def _specialist_model(name: str) -> Optional[Path]:
    """The recogniser file Docling's own copy of RapidOCR uses for this route."""
    folder = Path(os.getenv("DOCLING_ARTIFACTS_PATH", "/opt/docling-models")) / "RapidOcr"
    return next(iter(sorted(folder.glob(f"{name}_*_rec_*.onnx"), reverse=True)), None)


def _picture_reader(route: str) -> Callable[[bytes], List[str]]:
    """A function from a PNG to its lines of text, by the document's own reader."""
    engine, _, name = route.partition(":")
    if engine == "tesseract":
        def read(png: bytes) -> List[str]:
            out = subprocess.run(["tesseract", "stdin", "stdout", "-l", name],
                                 input=png, capture_output=True, timeout=120, check=True)
            return [l.strip() for l in out.stdout.decode("utf-8", "replace").splitlines() if l.strip()]
        return read

    import numpy as np
    from PIL import Image

    model = None if route == DEFAULT_OCR_ROUTE else _specialist_model(name)
    reader = _rapidocr(model) if model else _ocr_engine()

    def read(png: bytes) -> List[str]:
        result = reader(np.array(Image.open(io.BytesIO(png)).convert("RGB")), use_cls=model is None)
        return _ocr_lines(result.boxes if result.boxes is not None else [], result.txts or [])
    return read


def _word_count(text: str) -> float:
    """Words, counting two Chinese or Japanese characters as one."""
    cjk = len(re.findall(r"[\u3040-\u30ff\u3400-\u9fff]", text))
    return len(re.sub(r"[\u3040-\u30ff\u3400-\u9fff]+", " ", text).split()) + cjk / 2


def _ocr_lines(boxes, texts, tol: float = 0.6) -> List[str]:
    """Group OCR boxes into reading lines, left to right.

    Two boxes share a line when their vertical centres are closer than `tol`
    of the taller one's height. Keeping a code beside its meaning ("C = 21"")
    on one line is the whole point: chunked word by word, the pairing is lost.
    """
    items = []
    for box, text in zip(boxes, texts):
        text = (text or "").strip()
        if not text:
            continue
        ys = [p[1] for p in box]
        xs = [p[0] for p in box]
        items.append(((min(ys) + max(ys)) / 2, max(ys) - min(ys), min(xs), text))
    items.sort()
    rows: List[list] = []
    for it in items:
        last = rows[-1][-1] if rows else None
        if last is None or abs(it[0] - last[0]) > tol * max(it[1], last[1]):
            rows.append([])
        rows[-1].append(it)
    return ["  ".join(i[3] for i in sorted(r, key=lambda i: i[2])) for r in rows]


def _split_lines(lines: List[str], count_tokens, limit: int) -> List[str]:
    """Pack whole lines into pieces of at most `limit` tokens."""
    pieces: List[str] = []
    current: List[str] = []
    for line in lines:
        if current and count_tokens("\n".join(current + [line])) > limit:
            pieces.append("\n".join(current))
            current = []
        current.append(line)
    if current:
        pieces.append("\n".join(current))
    return pieces


def _figure_text(
    doc: DoclingDocument, pictures: Dict[int, bytes], chunker,
    route: str = DEFAULT_OCR_ROUTE, photo: Optional[Dict[int, str]] = None,
) -> Dict[int, Dict[str, Any]]:
    """{page: {"lines": [...], "chunks": [...]}} for figure pages whose words Docling dropped.

    For an uploaded photo, `photo` is what is about to be stored for each page.
    Docling's own text will not do there: it keeps a sign's words as part of a
    picture, where they show in the export and never reach a passage."""
    read = _picture_reader(route)
    out: Dict[int, Dict[str, Any]] = {}
    for n, png in sorted(pictures.items()):
        kept = doc.export_to_markdown(page_no=n, image_placeholder="")
        try:
            lines = read(png)
        except Exception:
            # Losing the OCR leaves the page as it was before this existed.
            logger.exception(f"OCR of figure page {n} failed")
            continue
        found, had = _word_count(" ".join(lines)), _word_count(kept)
        if photo is not None:
            # Docling's reading keeps columns and tables, so it stays unless it
            # lost more than a fifth of the words.
            if not found or _word_count(photo.get(n, "")) >= 0.8 * found:
                continue
        elif found < max(FIGURE_OCR_MIN_WORDS, FIGURE_OCR_RATIO * had):
            continue
        # The page's own heading in front of each piece, as contextualize()
        # does for Docling's chunks.
        heading = "" if photo is not None else next(
            (l.lstrip("#").strip() for l in kept.splitlines() if l.startswith("#")), "")
        tok = chunker.tokenizer
        budget = CHUNK_TOKENS - (tok.count_tokens(heading) + 1 if heading else 0)
        chunks = [
            f"{heading}\n{piece}" if heading else piece
            for piece in _split_lines(lines, tok.count_tokens, budget)
        ]
        out[n] = {"lines": lines, "chunks": chunks}
    return out


# A page with fewer letters than this in its text layer is read as a scan.
SCAN_PAGE_LETTERS = 50
# Enough text layer to name the language from it, as detect_language reads.
TEXT_LAYER_SAMPLE_PAGES = 20
# Scanned pages sampled: the first is read with the default reader, all are
# used to compare the readers when that reading is not a language.
SCAN_SAMPLE_PAGES = 3
# How sure the language of a default reading must be to route by it. Readable
# pages scored 0.98-1.00, unreadable scripts 0.54 at most (2026-12-05).
SCAN_LANGUAGE_CONFIDENCE = 0.9


# Lines of a page every reader is tried on when the language is in doubt.
READER_TRIAL_LINES = 12
# How much better than the default reader another must do. Every reader knows
# Latin letters, so on an English sign they all score within 0.03 of each other.
READER_MARGIN = 1.05


def _best_reader(pages: List[Any]) -> Tuple[str, str]:
    """The OCR route that reads these page images (arrays) best, and why.

    Each reader reads the widest lines and says how sure it is of each. The one
    sure of the most line wins: width times certainty, so a reader that reads
    only the phone number on an Arabic sign loses to one that reads the words.

    This replaced Tesseract's script detection (2026-12-14), which needs a page
    of text. On 33 short signs it sent an English one to the Cyrillic reader,
    which added a digit to a phone number, and left Russian, Korean, Arabic,
    Hindi, Thai and Greek ones with a reader that knows none of them.
    """
    import numpy as np

    # Not the shared _ocr_engine(): RapidOCR keeps use_det and use_rec from one
    # call to the next, so this would leave it finding no text for anyone else.
    default = _rapidocr()
    lines = []
    for page in pages:
        boxes = default(page, use_det=True, use_cls=False, use_rec=False).boxes
        for box in boxes if boxes is not None else []:
            (x0, y0), (x1, y1) = np.min(box, axis=0), np.max(box, axis=0)
            crop = page[max(0, int(y0)):int(y1) + 1, max(0, int(x0)):int(x1) + 1]
            if crop.size:
                lines.append(crop)
    lines = sorted(lines, key=lambda c: -c.shape[1])[:READER_TRIAL_LINES]
    if not lines:
        return DEFAULT_OCR_ROUTE, "no lines found"

    scores: Dict[str, float] = {}
    arabic = ""
    for name in ("default", *SPECIALIST_READERS):
        route, reader = f"rapidocr:{name}", default
        if name != "default":
            model = _specialist_model(name)
            if model is None:
                continue
            # Built for this and dropped: six kept in memory would cost the
            # worker what a wiring diagram needs.
            reader = _rapidocr(model)
        total = 0.0
        for crop in lines:
            got = reader(crop, use_det=False, use_cls=False, use_rec=True)
            if got.txts and (got.txts[0] or "").strip():
                total += crop.shape[1] * float(got.scores[0])
                if name == "arabic":
                    arabic += got.txts[0]
        scores[route] = total / sum(c.shape[1] for c in lines)
    best = max(scores, key=scores.get)
    if scores[best] < scores[DEFAULT_OCR_ROUTE] * READER_MARGIN:
        best = DEFAULT_OCR_ROUTE
    if best == "rapidocr:arabic":
        best = arabic_script_route(arabic)
    return best, ", ".join(f"{k.split(':')[1]} {v:.2f}" for k, v in sorted(scores.items(), key=lambda x: -x[1]))


def _ocr_route(data: bytes) -> Tuple[str, str]:
    """Which OCR reader a PDF's page images go to, and why (for the log).

    From the text layer's language when there is one: born-digital documents
    still have figures and stamps to OCR, in the document's own script.

    For a scan, one page is read with the default reader (PP-OCRv6: Latin
    scripts, Chinese, Japanese) and its language detected. A confident
    language picks the route: that is how Vietnamese reaches Tesseract's
    Vietnamese pack (0.95-0.99 of the characters, where the default read
    0.78-0.90). A reading that is not confidently any language means a script
    the default reader does not know, or too few words to tell (a sign, a
    label), and then the readers are compared (_best_reader). Measured 2026-12-05: every page the default can read came back
    0.98-1.00 sure of its language, Russian 0.14-0.15 and Korean 0.51-0.54.
    Anything that fails falls back to the default reader.
    """
    import numpy as np

    pdf = pypdfium2.PdfDocument(data)
    try:
        layers = [pdf[i].get_textpage().get_text_range()
                  for i in range(min(len(pdf), TEXT_LAYER_SAMPLE_PAGES))]
        code = detect_language("\n".join(layers))
        if code:
            return ocr_route(code), f"text layer is {code}"
        scans = [i for i, t in enumerate(layers) if sum(c.isalpha() for c in t) < SCAN_PAGE_LETTERS]
        if not scans:
            return DEFAULT_OCR_ROUTE, "no scanned pages"
        step = max(1, len(scans) // SCAN_SAMPLE_PAGES)
        pages = []
        for i in scans[::step][:SCAN_SAMPLE_PAGES]:
            pages.append(np.array(pdf[i].render(scale=200 / 72, grayscale=True).to_pil().convert("RGB")))
    finally:
        pdf.close()

    try:
        first = _ocr_engine()(pages[0])
        code, prob = detect_language_scored("\n".join(first.txts or []))
    except Exception:
        logger.exception("First reading of a scanned page failed")
        code, prob = None, 0.0
    if code and prob >= SCAN_LANGUAGE_CONFIDENCE:
        return ocr_route(code), f"scan reads as {code} ({prob:.2f})"

    try:
        route, why = _best_reader(pages)
    except Exception:
        logger.exception("Comparing the OCR readers failed")
        return DEFAULT_OCR_ROUTE, "comparing the readers failed"
    return route, f"language unclear ({code} {prob:.2f}); {why}"


IMAGE_EXTENSIONS = ("png", "jpg", "jpeg", "webp", "tif", "tiff")


def _image_as_pdf(data: bytes) -> bytes:
    """A photo or screenshot as a scanned PDF, one page per frame.

    A picture of text is a scan that skipped the scanner, so it takes the whole
    path scans already have: the language picks the OCR reader, tables keep
    their rows, and the picture is kept for the person reading the answer.
    Phones store a photo sideways with a note saying so; the note is applied
    first. The page is eleven inches on its long side, so OCR sees a photo at
    the size it sees a scan of a letter.
    """
    from PIL import Image, ImageOps, ImageSequence

    frames = []
    with Image.open(io.BytesIO(data)) as image:
        for frame in ImageSequence.Iterator(image):
            frame = ImageOps.exif_transpose(frame)
            if frame.mode in ("RGBA", "LA", "P"):
                # Clear areas become white paper, not black.
                frame = frame.convert("RGBA")
                paper = Image.new("RGBA", frame.size, "white")
                frame = Image.alpha_composite(paper, frame)
            frames.append(frame.convert("RGB"))
    out = io.BytesIO()
    frames[0].save(out, format="PDF", save_all=True, append_images=frames[1:],
                   resolution=max(frames[0].size) / 11, quality=92)
    return out.getvalue()


def _speaker_notes(doc: DoclingDocument) -> Dict[int, str]:
    """{slide: what the presenter wrote under it}. Docling reads these but
    leaves them out of its text, and they often say what the slide means."""
    notes: Dict[int, str] = {}
    for item, _ in doc.iterate_items(included_content_layers={ContentLayer.NOTES}):
        text = (getattr(item, "text", "") or "").strip()
        if text and item.prov:
            page = item.prov[0].page_no
            notes[page] = f"{notes[page]}\n{text}" if page in notes else text
    return notes


def read_document(data: bytes, filename: str) -> Dict[str, Any]:
    """Convert and chunk one file. Blocking; call it off the event loop.

    Returns {"units": [...], "pictures": {page: PNG bytes}, "paged": bool,
    "document": dict}. The document is Docling's own: every heading, list, table
    and where each sits on its page, before any of it is cut into chunks.
    A unit is {page_num, text, page_text}, the shape embed_and_store_pages
    takes. A PDF's unit numbers are its pages. Word and Markdown have no pages
    until something renders them, so a section (a run of chunks under the same
    top heading) stands in, as it did before.
    """
    name = filename
    photo = name.lower().rsplit(".", 1)[-1] in IMAGE_EXTENSIONS
    if photo:
        data, name = _image_as_pdf(data), name.rsplit(".", 1)[0] + ".pdf"
    route, why = DEFAULT_OCR_ROUTE, "not a PDF"
    if name.lower().endswith(".pdf"):
        try:
            route, why = _ocr_route(data)
        except Exception:
            logger.exception(f"Choosing the OCR reader for {filename} failed; using the default")
    logger.info(f"OCR for {filename}: {route} ({why})")
    converter, chunker = _tools(route)
    # A .txt file is read as Markdown: plain text is valid Markdown, and
    # Docling has no plain-text reader of its own.
    if name.lower().endswith(".txt"):
        name = name[:-4] + ".md"
    is_pdf = name.lower().endswith(".pdf")
    if name.lower().endswith(".pdf"):
        pdf = pypdfium2.PdfDocument(data)
        total = len(pdf)
        pdf.close()
        doc = DoclingDocument.concatenate([
            converter.convert(
                DocumentStream(name=name, stream=io.BytesIO(data)),
                page_range=(start, min(start + PAGE_WINDOW - 1, total)),
            ).document
            for start in range(1, total + 1, PAGE_WINDOW)
        ])
        rebuilt = _rebuild_discarded_tables(doc, data)
        if rebuilt:
            logger.info(f"{filename}: {rebuilt} table(s) rebuilt from word positions")
    else:
        doc = converter.convert(DocumentStream(name=name, stream=io.BytesIO(data))).document

    chunks = list(chunker.chunk(doc))
    paged = any(_first_page(c) for c in chunks)

    units: List[Dict[str, Any]] = []
    section, last_heading = 0, object()
    for chunk in chunks:
        # contextualize() puts the chunk's heading path in front of its text,
        # which is Docling's intended input for an embedder: a row of a table
        # three pages into a section still says which section it is in.
        text = chunker.contextualize(chunk).strip()
        if not text:
            continue
        if paged:
            page = _first_page(chunk) or (units[-1]["page_num"] if units else 1)
        else:
            heading = (chunk.meta.headings or [None])[0]
            if heading != last_heading or section == 0:
                section, last_heading = section + 1, heading
            page = section
        units.append({"page_num": page, "text": text})

    notes = _speaker_notes(doc) if name.lower().endswith(".pptx") else {}
    for n, said in sorted(notes.items()):
        title = next((u["text"].splitlines()[0] for u in units if u["page_num"] == n), "")
        units.append({"page_num": n, "text": f"{title}\nSpeaker notes: {said}".strip()})

    pictures = _figure_pages(doc, data, every=photo) if is_pdf else {}
    stored: Dict[int, str] = {}
    for u in units:
        stored[u["page_num"]] = stored.get(u["page_num"], "") + "\n" + u["text"]
    figure_text = _figure_text(doc, pictures, chunker, route, stored if photo else None) if pictures else {}
    if photo:
        # The better reading replaces Docling's partial one, not added to it.
        units = [u for u in units if u["page_num"] not in figure_text]
    for n, read in figure_text.items():
        units.extend({"page_num": n, "text": c} for c in read["chunks"])

    # A figure page often starts no chunk: Goodman GSZC7 p7, the nomenclature
    # diagram, is a heading and two pictures, and HybridChunker folds a bare
    # heading into the next chunk. Without a unit of its own the page is never
    # stored, so it cannot be cited, read, or have its image opened.
    if paged:
        have = {u["page_num"] for u in units}
        for n in sorted(set(pictures) - have):
            text = doc.export_to_markdown(page_no=n, image_placeholder="").strip()
            if text:
                units.append({"page_num": n, "text": text})

    # The page a reader opens from a citation, and the text read_page returns.
    if paged:
        page_text = {
            n: doc.export_to_markdown(page_no=n, image_placeholder="").strip() for n in {u["page_num"] for u in units}
        }
        # The OCR'd words go into the page the reader sees too, or an answer
        # could cite a page whose text does not contain what it quotes.
        for n, read in figure_text.items():
            before = "" if photo else page_text[n].rstrip() + "\n\n"
            page_text[n] = before + "\n".join(read["lines"])
        for n, said in notes.items():
            page_text[n] = page_text[n].rstrip() + "\n\nSpeaker notes: " + said
    else:
        page_text = {}
        for u in units:
            page_text.setdefault(u["page_num"], []).append(u["text"])
        page_text = {n: "\n\n".join(t) for n, t in page_text.items()}
    for u in units:
        u["page_text"] = page_text[u["page_num"]]

    return {"units": units, "pictures": pictures, "paged": paged, "document": doc.export_to_dict()}


# Raise the first number when a change here should read documents afresh: a kept
# reading made by another version is not used.
READER_VERSION = f"1/docling-{version('docling')}"


class DoclingProcessor(FileProcessor):
    """PDF, Word, PowerPoint, web pages, emails, pictures, Markdown and text."""

    def __init__(self, store: RepositoryManager):
        super().__init__()
        self.store = store

    async def process(self, file_data: bytes, file_id: int, user_id: int,
                      filename: str, **kwargs) -> Dict[str, Any]:
        # The same file_type values the old readers stored: pdf, docx, text.
        # A picture is read as a scanned page, so it is a pdf here too.
        ext = os.path.splitext(filename)[1].lower().strip(".")
        file_type = "pdf" if ext in IMAGE_EXTENSIONS else ext if ext in ("pdf", "docx", "pptx") else "text"
        # Reading is the slow part: minutes for a manual, against seconds for
        # the rest. So it is kept, and a run that stopped after it (the AI
        # service was down) goes on from there.
        record = await self.store.file_repo.get_file_by_id(int(file_id)) or {}
        kept = await saved_reading(record, READER_VERSION) if record.get("workspace_id") else None
        if kept:
            logger.info(f"Using the kept reading of {filename} (file {file_id})")
            units = [{**u, "page_text": kept["pages"][str(u["page_num"])]} for u in kept["units"]]
        else:
            logger.info(f"Reading {filename} (file {file_id}) with Docling")
            try:
                read = await asyncio.to_thread(read_document, file_data, filename)
            except Exception as e:
                self._log_error(f"Docling could not read {filename}", e)
                return self._failed(file_id, file_type, "This document could not be read")
            units = read["units"]
            if read["pictures"]:
                await self._store_figures(read["pictures"], int(file_id), units)
            if units and record.get("workspace_id"):
                await save_reading(record, {
                    "version": READER_VERSION,
                    "units": [{k: v for k, v in u.items() if k != "page_text"} for u in units],
                    "pages": {str(u["page_num"]): u["page_text"] for u in units},
                    "document": read["document"],
                })

        try:
            await self.store.file_repo.update_file_status(int(file_id), "embedding")
        except Exception:
            logger.debug("Non-fatal: could not update status to 'embedding'")

        result = await self.embed_and_store_pages(
            units, file_id=int(file_id), user_id=user_id,
            filename=filename, file_type=file_type,
        )

        # A document that extracted nothing is a failure, not a success: left
        # "processed" it sits in the file list looking ready and answers
        # nothing. Counted across the whole document, so a resumed run that
        # finds everything already stored is finished, not empty.
        if result["stored_chunks"] == 0 and result["skipped_pages"] == 0:
            logger.error(f"No chunks extracted from {filename}; marking it failed")
            try:
                await self.store.file_repo.update_file_status(int(file_id), "failed")
            except Exception:
                logger.debug("Non-fatal: could not update status to 'failed'")
            return self._failed(file_id, file_type, "No content could be extracted from this document")

        return {
            "success": True,
            "file_id": file_id,
            "metadata": {
                "page_count": result["total_pages"],
                "chunk_count": result["stored_chunks"],
                "resumed_pages": result["skipped_pages"],
                "processor_type": "docling",
            },
        }

    async def _store_figures(self, pictures: Dict[int, bytes], file_id: int,
                             units: List[Dict[str, Any]]) -> None:
        """Keep each figure page's image beside its text, for the reader.

        Best effort: a figure that could not be stored must not fail the page.
        """
        record = await self.store.file_repo.get_file_by_id(file_id)
        workspace_id = (record or {}).get("workspace_id")
        if workspace_id is None:
            return
        urls: Dict[int, str] = {}
        for page, png in pictures.items():
            try:
                url = await store_document_bytes(
                    png, workspace_id, file_id, f"figure-p{page}.png"
                )
                if url:
                    urls[page] = url
            except Exception as e:
                logger.warning(f"Could not store the figure for page {page}: {type(e).__name__}")
        for u in units:
            if u["page_num"] in urls:
                u["flags"] = {"figure_url": urls[u["page_num"]]}

    @staticmethod
    def _failed(file_id, file_type: str, error: str) -> Dict[str, Any]:
        return {"success": False, "file_id": file_id, "error": error,
                "metadata": {"processor_type": "docling", "file_type": file_type}}
